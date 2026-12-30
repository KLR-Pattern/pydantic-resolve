"""
Dynamic Pydantic model builder based on GraphQL field selection.
"""

from pydantic import ConfigDict
from enum import Enum
from typing import Any, Optional, get_type_hints, get_args, Annotated
from pydantic import BaseModel, create_model, Field
from pydantic.functional_serializers import PlainSerializer
from functools import lru_cache

from pydantic_resolve.constant import (
    ENSURE_SUBSET_REFERENCE,
    ER_DIAGRAM_PRE_GENERATOR,
    GRAPHQL_PAGINATION_FIELD_PREFIX,
    GRAPHQL_PAGINATION_TREE_FIELD,
)
from pydantic_resolve.utils.er_diagram import ErDiagram, Relationship
from pydantic_resolve.utils.class_util import safe_issubclass
from pydantic_resolve.utils.types import get_core_types, _is_optional, _is_list
from pydantic_resolve.utils.depend import Loader
from pydantic_resolve.graphql.types import FieldSelection
from pydantic_resolve.graphql.pagination.types import typename_field_definitions
from pydantic_resolve import analysis


def _enum_name_serializer(v):
    """
    Serializer function for enum types to output enum name.

    Args:
        v: Enum value or any other value

    Returns:
        Enum name (e.g., "ADMIN") if enum, otherwise the value unchanged
    """
    if isinstance(v, Enum):
        return v.name
    return v


class ResponseBuilder:
    """Dynamically create Pydantic models based on field selection

    Class Structure:
    ─────────────────────────────────────────────────────────────────
    ResponseBuilder
    ├── build_response_model()              # Main entry (~30 lines)
    │
    ├── [Field Building]
    │   ├── _build_field_definition()       # Build single field definition
    │   ├── _try_build_nested_field()       # Try to build nested Pydantic model
    │   ├── _build_nested_type()            # Build type tuple for nested model
    │   └── _build_scalar_field()           # Build scalar field definition
    │
    ├── [FK & Relationships]
    │   ├── _add_fk_fields()                # Add foreign key fields
    │   ├── _add_relationship_fields()      # Add relationship fields from ERD
    │   ├── _build_relationship_field()     # Build field with AutoLoad annotation
    │   └── _extract_entity_type()          # Extract entity from list[Entity]
    │
    ├── [Utilities]
    │   ├── _get_type_hints()               # Safely get type hints
    │   └── _create_model()                 # Create dynamic Pydantic model
    │
    └── [FK Detection (cached)]
        ├── _get_required_fk_fields()       # Public wrapper
        ├── _get_required_fk_fields_cached() # LRU cached implementation
        └── _find_relationship()            # Find relationship by field name
    ─────────────────────────────────────────────────────────────────
    """

    def __init__(self, er_diagram: ErDiagram, resolver_class: type = None, enable_from_attribute_in_type_adapter: bool = False, enable_pagination: bool = False):
        """
        Args:
            er_diagram: Entity relationship diagram
            resolver_class: Resolver class for cache isolation and pre-analysis.
                           If provided, response models will be pre-analyzed and cached.
            enable_from_attribute_in_type_adapter: Enable Pydantic from_attributes mode.
                           Allows loaders to return Pydantic instances instead of dictionaries.
            enable_pagination: When True, one-to-many fields build Result types.
        """
        self.er_diagram = er_diagram
        self.entity_map = {cfg.kls: cfg for cfg in er_diagram.entities}
        self.resolver_class = resolver_class
        self.enable_from_attribute_in_type_adapter = enable_from_attribute_in_type_adapter
        self.enable_pagination = enable_pagination
        # Bind lru_cache to instance method
        # This provides LRU eviction + thread safety + instance isolation
        self._build_cached = lru_cache(maxsize=256)(self._build_model_impl)

    def build_response_model(
        self,
        entity: type,
        field_selection: FieldSelection,
        parent_path: str = ""
    ) -> type[BaseModel]:
        """
        Recursively build Pydantic response model (with caching).

        This method checks the cache first and returns cached models when available.
        The cache key is based on entity identity and field selection structure,
        excluding arguments (as they don't affect model structure).

        Args:
            entity: Base entity class
            field_selection: Field selection
            parent_path: Parent path (for debugging)

        Returns:
            Dynamically created Pydantic model class

        Caching Behavior:
        ─────────────────────────────────────────────────────────────────
        - Same query structure with different arguments hits cache:
          { user(id: 1) { name } } and { user(id: 2) { name } }
        - Different query structure misses cache:
          { user { name } } and { user { email } }


             Example Transformation:

        ─────────────────────────────────────────────────────────────────
        GraphQL Query:
            { users { id name posts { title } } }

        Input:
            UserEntity: { id, name, posts: list[PostEntity] }
            FieldSelection: { users: { id, name, posts: { title } } }

        Process:
            1. UserEntity → UserResponse (id, name, posts)
            2. posts field triggers recursive call
            3. PostEntity → PostResponse (title)
            4. Implicit AutoLoad resolves relationships via field name matching

        Output (dynamic models):
            class PostResponse(BaseModel):
                title: str

            class UserResponse(BaseModel):
                id: int
                name: str
                posts: list[PostResponse] = []

        Key Implementation Details:
        ─────────────────────────────────────────────────────────────────
        1. Model Name Uniqueness:
           - Uses id(field_selection) suffix: "UserResponse_4302384832"
           - Prevents conflicts when same entity queried with different fields
           - Example: { userA: user { id }, userB: user { name } }
                     → UserResponse_4302384832 vs UserResponse_4302384987

        2. ENSURE_SUBSET_REFERENCE:
           - Dynamic model sets __pydantic_resolve_subset__ = original entity
           - Allows ErLoaderPreGenerator.prepare() to find entity config
           - Required for AutoLoad annotation to resolve correct loader
        ─────────────────────────────────────────────────────────────────
        """
        return self._build_cached(entity, field_selection, parent_path)

    def _build_model_impl(
        self,
        entity: type,
        field_selection: FieldSelection,
        parent_path: str
    ) -> type[BaseModel]:
        """
        Core model building logic (cached by lru_cache).
        """
        # Save and reset pending paginated fields for this model level
        saved_pending = getattr(self, '_pending_result_fields', [])
        self._pending_result_fields = []

        field_definitions: dict[str, tuple[type, Any]] = {}
        type_hints = self._get_type_hints(entity)
        entity_cfg = self.entity_map.get(entity)
        is_registered = entity_cfg is not None

        # Step 1: Process all selected fields
        if field_selection.sub_fields:
            for field_name, selection in field_selection.sub_fields.items():
                if selection.name == "__typename":
                    continue
                if field_name not in type_hints:
                    continue

                # Skip if already processed (relationships handled in Step 3)
                if field_name in field_definitions:
                    continue

                field_def = self._build_field_definition(
                    type_hints[field_name], selection, parent_path
                )
                if field_def:
                    field_definitions[field_name] = field_def

        # Synthetic meta-field: __typename resolves to the GraphQL type name
        # of this selection's object type (the entity class name for entity
        # response models). Field names starting with '_' are private in
        # Pydantic, so the model field is internal + serialization_alias.
        typename_keys = [
            response_key
            for response_key, selection in (field_selection.sub_fields or {}).items()
            if selection.name == "__typename"
        ]
        field_definitions.update(
            typename_field_definitions(typename_keys, entity.__name__)
        )

        # Step 2: Auto-include foreign key fields (for AutoLoad)
        if is_registered:
            self._add_fk_fields(entity, field_selection, type_hints, field_definitions)

        # Step 2.5: Add pagination arg fields for paginated relationships
        if is_registered and field_selection.sub_fields:
            self._add_pagination_fields(entity, field_selection, field_definitions)

        # Step 3: Process relationship fields (ERD-based)
        if is_registered and field_selection.sub_fields:
            self._add_relationship_fields(
                entity, field_selection, field_definitions, parent_path
            )

        # Collect pending paginated fields for this model, then restore parent's list
        pending_result_fields = self._pending_result_fields
        self._pending_result_fields = saved_pending

        return self._create_model(entity, field_selection, field_definitions, pending_result_fields)

    # ========== Helper Methods for Field Building ==========

    def _build_field_definition(
        self,
        field_type: type,
        selection: FieldSelection,
        parent_path: str
    ) -> Optional[tuple[type, Any]]:
        """
        Build a single field definition.

        Returns None if field should be skipped.

        Example:
        ─────────────────────────────────────────────────────────────────
        Input:  field_type = str, selection.alias = None
        Output: (str, ...)

        Input:  field_type = Optional[str], selection.alias = "userName"
        Output: (Optional[str], Field(serialization_alias="userName"))

        Input:  field_type = list[PostEntity], selection.sub_fields = {title, content}
        Output: (list[PostResponse_123], [])  # recursive call to build nested model
        ─────────────────────────────────────────────────────────────────
        """
        # Handle nested Pydantic models with sub-field selections
        if selection.sub_fields:
            nested_def = self._try_build_nested_field(field_type, selection, parent_path)
            if nested_def is not None:
                return nested_def

        # Handle scalar fields (no sub-fields)
        return self._build_scalar_field(field_type)

    def _try_build_nested_field(
        self,
        field_type: type,
        selection: FieldSelection,
        parent_path: str
    ) -> Optional[tuple[type, Any]]:
        """
        Try to build nested field definition for Pydantic models.

        Returns None if no nested Pydantic model found.

        Example:
        ─────────────────────────────────────────────────────────────────
        Input:  field_type = list[PostEntity], selection.sub_fields = {title}
        Process:
            1. get_core_types() extracts [PostEntity]
            2. PostEntity is BaseModel subclass → recursive build
            3. _build_nested_type() wraps with list[]
        Output: (list[PostResponse_123], [])

        Input:  field_type = str, selection.sub_fields = None
        Output: None  # not a Pydantic model, fallback to scalar
        ─────────────────────────────────────────────────────────────────
        """
        core_types = get_core_types(field_type)

        for core_type in core_types:
            if safe_issubclass(core_type, BaseModel):
                nested_model = self.build_response_model(
                    core_type, selection, parent_path
                )
                return self._build_nested_type(field_type, nested_model)

        # No nested Pydantic model found, return None to use scalar logic
        return None

    def _build_nested_type(
        self,
        field_type: type,
        nested_model: type[BaseModel]
    ) -> tuple[type, Any]:
        """
        Build type tuple for nested model based on container type.

        Example:
        ─────────────────────────────────────────────────────────────────
        Input:  field_type = list[PostEntity], nested_model = PostResponse
        Output: (list[PostResponse], [])

        Input:  field_type = Optional[UserEntity], nested_model = UserResponse
        Output: (Optional[UserResponse], None)

        Input:  field_type = UserEntity (plain), nested_model = UserResponse
        Output: (UserResponse, ...)  # required field
        ─────────────────────────────────────────────────────────────────
        """
        # Case 1: List container
        if _is_list(field_type):
            return (list[nested_model], [])

        # Case 2: Optional (Union[X, None])
        if _is_optional(field_type):
            return (Optional[nested_model], None)

        # Case 3: Plain required type
        return (nested_model, ...)

    def _build_scalar_field(
        self,
        field_type: type,
    ) -> tuple[type, Any]:
        """
        Build field definition for scalar types.

        Example:
        ─────────────────────────────────────────────────────────────────
        Input:  field_type = int
        Output: (int, ...)  # ... means required field

        Input:  field_type = UserRole (Enum)
        Output: (Annotated[UserRole, PlainSerializer(_enum_name_serializer)], ...)
        ─────────────────────────────────────────────────────────────────
        """
        # Check if field type is an Enum - use PlainSerializer for GraphQL convention
        core_types = get_core_types(field_type)
        for core_type in core_types:
            if safe_issubclass(core_type, Enum):
                # Wrap enum type with PlainSerializer to output enum.name
                serialized_type = Annotated[field_type, PlainSerializer(_enum_name_serializer)]
                return (serialized_type, ...)

        # Non-enum scalar field
        return (field_type, ...)

    # ========== Helper Methods for FK and Relationships ==========

    def _add_fk_fields(
        self,
        entity: type,
        field_selection: FieldSelection,
        type_hints: dict[str, type],
        field_definitions: dict[str, tuple[type, Any]]
    ) -> None:
        """
        Add required foreign key fields to field definitions.

        Example:
        ─────────────────────────────────────────────────────────────────
        Scenario: UserEntity has Relationship(fk='id', target=PostEntity, name='posts')
                  Query selects 'posts' field which needs 'id' for AutoLoad

        Before:
            field_definitions = {'name': (str, ...)}

        After:
            field_definitions = {'name': (str, ...), 'id': (int, ...)}

        Why: implicit AutoLoad needs the FK field to fetch related posts
        ─────────────────────────────────────────────────────────────────
        """
        selected_fields = set(field_selection.sub_fields.keys()) if field_selection.sub_fields else set()
        fk_fields = self._get_required_fk_fields(entity, selected_fields)

        for fk_field in fk_fields:
            if fk_field not in field_definitions and fk_field in type_hints:
                field_definitions[fk_field] = (type_hints[fk_field], Field(exclude=True))

    def _add_pagination_fields(
        self,
        entity: type,
        field_selection: FieldSelection,
        field_definitions: dict[str, tuple[type, Any]]
    ) -> None:
        """Add hidden pagination argument fields for paginated list fields.

        For each paginated list field selected in the query, injects:
        - pydantic_resolve_pag_{field_name}: PageArgs | None (resolved at execution time)

        These hidden fields are read by the resolve method attached
        directly by _build_relationship_field.

        NOTE: We store None as the default (not a specific PageArgs) because
        the response model is cached by (entity, field_selection) where
        field_selection intentionally excludes arguments from its hash.
        The actual PageArgs values are injected at execution time via
        inject_pagination_args().
        """
        if not self.enable_pagination:
            return

        from pydantic_resolve.graphql.pagination.types import PageArgs

        for field_name, selection in (field_selection.sub_fields or {}).items():
            relationship = self._find_relationship(entity, field_name)
            if not relationship or not relationship.is_list_relationship:
                continue

            # Only handle paginated fields (with page_loader)
            if relationship.page_loader is None:
                continue

            # Use field_name for hidden field keys so they match
            # the resolve method's getattr lookups
            hidden_field = f'{GRAPHQL_PAGINATION_FIELD_PREFIX}{field_name}'
            field_definitions[hidden_field] = (
                PageArgs,
                Field(default=None, exclude=True, repr=False),
            )

        # Add pagination tree for nested pagination injection.
        # Include any model that has relationship sub-fields, not just direct
        # paginated lists, so the tree can propagate through many-to-one hops.
        if any(
            self._find_relationship(entity, field_name) is not None
            for field_name in (field_selection.sub_fields or {})
        ):
            field_definitions[GRAPHQL_PAGINATION_TREE_FIELD] = (
                dict,
                Field(default=None, exclude=True, repr=False),
            )

    def inject_pagination_args(
        self,
        instances: list,
        entity: type,
        field_selection: 'FieldSelection',
    ) -> None:
        """Inject PageArgs into model instances at execution time.

        This must be called after model_validate() and before resolver.resolve()
        because the response model is cached and cannot hold query-specific
        PageArgs in its field defaults.

        Recursively collects ALL levels of PageArgs (including nested
        paginated fields) and stores them as a tree on each root instance.
        The Resolver reads this tree to inject nested PageArgs into child
        instances after each level is resolved.
        """

        tree = self._collect_pagination_tree(entity, field_selection)
        if not tree:
            return

        for inst in instances:
            if hasattr(inst, GRAPHQL_PAGINATION_TREE_FIELD):
                object.__setattr__(inst, GRAPHQL_PAGINATION_TREE_FIELD, tree)
            # Also inject root-level pagination fields
            for field_name, (page_args, _) in tree.items():
                hidden_field = f'{GRAPHQL_PAGINATION_FIELD_PREFIX}{field_name}'
                if hasattr(inst, hidden_field):
                    object.__setattr__(inst, hidden_field, page_args)

    def _collect_pagination_tree(
        self,
        entity: type,
        field_selection: 'FieldSelection',
    ) -> dict:
        """Recursively collect PageArgs for all levels of paginated fields.

        Returns a dict mapping field_name -> (PageArgs, nested_tree).
        The nested_tree contains the same structure for deeper levels.

        Also traverses through many-to-one relationships so that nested
        paginated lists behind many-to-one hops receive their PageArgs.
        """
        from pydantic_resolve.graphql.pagination.types import PageArgs

        if not field_selection.sub_fields:
            return {}

        result = {}
        for field_name, selection in field_selection.sub_fields.items():
            relationship = self._find_relationship(entity, field_name)
            if not relationship:
                continue

            if relationship.is_list_relationship and relationship.page_loader is not None:
                # List relationship: collect PageArgs and recurse into items
                args = selection.arguments or {}
                page_args = PageArgs(
                    limit=args.get('limit'),
                    offset=args.get('offset', 0),
                    default_page_size=relationship.default_page_size,
                    max_page_size=relationship.max_page_size,
                )

                nested_tree = {}
                items_sel = (selection.sub_fields or {}).get('items')
                if items_sel and items_sel.sub_fields:
                    actual_entity = self._extract_entity_type(relationship.target)
                    if actual_entity:
                        nested_tree = self._collect_pagination_tree(actual_entity, items_sel)

                result[field_name] = (page_args, nested_tree)

            elif not relationship.is_list_relationship:
                # Many-to-one: recurse directly (no items wrapper)
                sub_sel = selection.sub_fields
                if sub_sel:
                    actual_entity = self._extract_entity_type(relationship.target)
                    if actual_entity:
                        wrapped_sel = FieldSelection(sub_fields=sub_sel)
                        nested_tree = self._collect_pagination_tree(actual_entity, wrapped_sel)
                        if nested_tree:
                            result[field_name] = (None, nested_tree)

        return result

    def _add_relationship_fields(
        self,
        entity: type,
        field_selection: FieldSelection,
        field_definitions: dict[str, tuple[type, Any]],
        parent_path: str
    ) -> None:
        """
        Add relationship fields based on ERD configuration.

        Example:
        ─────────────────────────────────────────────────────────────────
        Scenario: UserEntity.__relationships__ = [
            Relationship(fk='id', target=list[PostEntity], name='posts', loader=post_loader)
        ]
        Query: { users { id posts { title } } }

        Process:
            1. 'posts' not in field_definitions (not a direct field)
            2. _find_relationship('posts') finds the Relationship
            3. _build_relationship_field() creates field type (implicit AutoLoad)

        Result:
            field_definitions['posts'] = (
                list[PostResponse],
                []
            )
        ─────────────────────────────────────────────────────────────────
        """
        for field_name, selection in field_selection.sub_fields.items():
            # Skip already processed fields
            if field_name in field_definitions:
                continue

            # Find relationship (moved before sub_fields check)
            relationship = self._find_relationship(entity, field_name)
            if not relationship:
                # Not a relationship field — skip if no sub-fields
                if not selection.sub_fields:
                    continue
                continue

            # Skip non-scalar relationships without sub-selections
            if not selection.sub_fields and not self._is_scalar_relationship(relationship):
                continue

            # Build relationship field
            field_def = self._build_relationship_field(relationship, selection, parent_path)
            if field_def:
                field_definitions[field_name] = field_def

    def _build_relationship_field(
        self,
        relationship: Relationship,
        selection: FieldSelection,
        parent_path: str,
    ) -> Optional[tuple[type, Any]]:
        """
        Build field definition for a relationship.

        Handles two cases:
        1. Paginated list field (when enable_pagination and page_loader): Result type with
           directly attached resolve method (bypasses AutoLoad entirely)
        2. Regular list/many-to-one field: implicit AutoLoad via field name matching
        """
        target_kls = relationship.target
        is_paginated = (
            self.enable_pagination
            and _is_list(target_kls)
            and relationship.page_loader is not None
        )
        validation_alias = f"__pydantic_resolve_skip_{relationship.name}"

        # Handle scalar targets (str, int, etc.) — skip recursive model building
        if self._is_scalar_relationship(relationship):
            return (
                Optional[target_kls],
                Field(
                    default=None,
                    validation_alias=validation_alias,
                ),
            )

        # Extract actual entity type
        actual_entity = self._extract_entity_type(target_kls)
        if actual_entity is None:
            return None

        if _is_list(target_kls) and is_paginated:
            # Paginated field: build {Entity}Result type
            # Extract 'items' sub-selection for the node model
            items_selection = None
            if selection.sub_fields:
                items_sel = selection.sub_fields.get('items')
                if items_sel:
                    items_selection = items_sel

            # Build node model from items sub-selection
            node_model = self.build_response_model(
                actual_entity,
                items_selection or FieldSelection(),
                parent_path,
            )

            # Create {Entity}Result type
            from pydantic_resolve.graphql.pagination.types import create_result_type
            result_typename_keys: list[str] = []
            pagination_selection = None
            pagination_typename_keys: list[str] = []
            if selection.sub_fields:
                result_typename_keys = [
                    response_key
                    for response_key, sel in selection.sub_fields.items()
                    if sel.name == '__typename'
                ]
                pag_sel = selection.sub_fields.get('pagination')
                if pag_sel is not None and pag_sel.sub_fields:
                    pagination_selection = {
                        response_key
                        for response_key, sel in pag_sel.sub_fields.items()
                        if sel.name != '__typename'
                    }
                    pagination_typename_keys = [
                        response_key
                        for response_key, sel in pag_sel.sub_fields.items()
                        if sel.name == '__typename'
                    ]
            result_type = create_result_type(
                node_model,
                pagination_selection=pagination_selection,
                typename_keys=result_typename_keys,
                result_type_name=f"{actual_entity.__name__}Result",
                pagination_typename_keys=pagination_typename_keys,
            )

            # Store resolve method info for later attachment
            # (resolved in _attach_result_resolve_methods)
            model_field_name = relationship.name
            if not hasattr(self, '_pending_result_fields'):
                self._pending_result_fields = []
            self._pending_result_fields.append((model_field_name, relationship))

            base_type = result_type
            return (
                base_type,
                Field(
                    default=None,
                    validation_alias=validation_alias,
                ),
            )

        elif _is_list(target_kls):
            # Regular list field: implicit AutoLoad via field name matching
            nested_model = self.build_response_model(
                actual_entity, selection, parent_path
            )
            return (
                list[nested_model],
                Field(
                    default=[],
                    validation_alias=validation_alias,
                ),
            )

        else:
            # Many-to-one: implicit AutoLoad via field name matching
            nested_model = self.build_response_model(
                actual_entity, selection, parent_path
            )
            return (
                Optional[nested_model],
                Field(
                    default=None,
                    validation_alias=validation_alias,
                ),
            )

    def _is_scalar_relationship(self, relationship: Relationship) -> bool:
        """Check if a relationship targets a scalar type (not a BaseModel)."""
        target = relationship.target
        core_types = get_core_types(target)
        return not any(safe_issubclass(ct, BaseModel) for ct in core_types)

    def _extract_entity_type(self, target_kls: type) -> Optional[type]:
        """
        Extract entity type from potentially generic type like list[Entity].

        Example:
        ─────────────────────────────────────────────────────────────────
        Input:  list[PostEntity]
        Output: PostEntity

        Input:  Optional[UserEntity]
        Output: UserEntity

        Input:  CommentEntity
        Output: CommentEntity
        ─────────────────────────────────────────────────────────────────
        """
        if _is_list(target_kls):
            args = get_args(target_kls)
            return args[0] if args else None

        return target_kls

    # ========== Utility Methods ==========

    def _get_type_hints(self, entity: type) -> dict[str, type]:
        """
        Safely get type hints for an entity.

        Example:
        ─────────────────────────────────────────────────────────────────
        Input:  UserEntity (with fields: id: int, name: str, posts: list[Post])
        Output: {'id': int, 'name': str, 'posts': list[Post]}

        Input:  Invalid class with forward reference issues
        Output: {}  # graceful fallback
        ─────────────────────────────────────────────────────────────────
        """
        try:
            return get_type_hints(entity)
        except Exception:
            return {}

    def _is_entity_from_attributes_enabled(self, entity: type) -> bool:
        if not safe_issubclass(entity, BaseModel):
            return False
        return bool(entity.model_config.get("from_attributes"))

    def _create_model(
        self,
        entity: type,
        field_selection: FieldSelection,
        field_definitions: dict[str, tuple[type, Any]],
        pending_result_fields: list = None,
    ) -> type[BaseModel]:
        """
        Create dynamic Pydantic model with proper configuration.
        """
        model_name = f"{entity.__name__}Response_{id(field_selection)}"

        # Create model with config to serialize enums as their names (GraphQL convention)
        # Enable from_attributes to allow Pydantic instances as input (for nested relationships)
        enable_from_attributes = (
            self.enable_from_attribute_in_type_adapter
            or self._is_entity_from_attributes_enabled(entity)
        )
        config = ConfigDict(
            use_enum_values=False,
            from_attributes=enable_from_attributes
        )

        dynamic_model = create_model(
            model_name,
            __base__=BaseModel,
            __cls_kwargs__=config,
            **field_definitions
        )

        # Set ENSURE_SUBSET_REFERENCE to point to original entity
        # This allows ErLoaderPreGenerator.prepare() to find original entity config
        setattr(dynamic_model, ENSURE_SUBSET_REFERENCE, entity)

        # Attach resolve methods for paginated fields BEFORE pre-analyze,
        # so the analysis scan discovers them and caches correct metadata.
        self._attach_paged_resolve_methods(dynamic_model, pending_result_fields or [])

        # Pre-analyze the model if resolver_class is provided
        # This caches metadata early, avoiding repeated analysis in Resolver.resolve()
        if self.resolver_class is not None:
            self._pre_analyze_model(dynamic_model)

        return dynamic_model

    def _pre_analyze_model(self, model: type[BaseModel]) -> None:
        """
        Pre-analyze a response model and cache its metadata.

        This method is called automatically after model creation in _create_model().
        It runs the analysis scan once and caches the result, so that subsequent
        Resolver.resolve() calls can skip the analysis step.

        Args:
            model: The dynamically built response model to analyze
        """
        from pydantic_resolve.resolver import _get_metadata_from_cache, _set_metadata_to_cache

        resolver_class_id = id(self.resolver_class)

        # Skip if already cached (e.g., nested model already analyzed)
        if _get_metadata_from_cache(resolver_class_id, model) is not None:
            return

        # Get er_pre_generator from resolver_class
        er_pre_generator = getattr(self.resolver_class, ER_DIAGRAM_PRE_GENERATOR, None)

        # Run analysis
        metadata = analysis.convert_metadata_key_as_kls(
            analysis.Analytic(er_pre_generator=er_pre_generator).scan(model)
        )

        # Cache the result
        _set_metadata_to_cache(resolver_class_id, model, metadata)

    def _attach_paged_resolve_methods(self, model: type[BaseModel], pending_fields: list) -> None:
        """Attach resolve methods for paginated fields.

        These resolve methods bypass AutoLoad entirely. They read PageArgs
        from hidden fields injected by _add_pagination_fields and create
        PageLoadCommand keys for the paginated DataLoader.
        """
        if not pending_fields:
            return

        for field_name, relationship in pending_fields:
            # field_name is the relationship name (e.g. 'articles')
            method_name = f'resolve_{field_name}'
            if hasattr(model, method_name):
                continue

            def _make_resolve_method(rel: Relationship, fld_name: str):
                from pydantic_resolve.graphql.pagination.types import PageArgs, PageLoadCommand

                def resolve_method(self, loader=Loader(rel.page_loader)):
                    fk = getattr(self, rel.fk)
                    if fk is None:
                        return None

                    # Hidden fields use the field name
                    page_args = getattr(self, f'{GRAPHQL_PAGINATION_FIELD_PREFIX}{fld_name}', None)
                    if page_args is None:
                        page_args = PageArgs(default_page_size=rel.default_page_size)

                    return loader.load(PageLoadCommand(
                        fk_value=fk,
                        page_args=page_args,
                    ))

                return resolve_method

            method = _make_resolve_method(relationship, field_name)
            method.__name__ = method_name
            method.__qualname__ = f'{model.__name__}.{method_name}'
            setattr(model, method_name, method)

    # ========== FK Field Detection (with caching) ==========

    def _get_required_fk_fields(self, entity: type, selected_fields: set[str]) -> set[str]:
        """
        Determine foreign key fields required by AutoLoad (with caching)

        Args:
            entity: Entity class
            selected_fields: Set of selected field names

        Returns:
            Set of foreign key field names that need to be included

        Example:
        ─────────────────────────────────────────────────────────────────
        Scenario:
            UserEntity.__relationships__ = [
                Relationship(fk='id', target=list[PostEntity], name='posts')
            ]
            Query selects: {'id', 'name', 'posts'}

        Process:
            1. Look up relationships for 'posts' field
            2. Find Relationship with name='posts'
            3. Extract fk='id' (the FK needed for AutoLoad)

        Output: {'id'}
        ─────────────────────────────────────────────────────────────────
        """
        return self._get_required_fk_fields_cached(entity, frozenset(selected_fields))

    @lru_cache(maxsize=128)
    def _get_required_fk_fields_cached(self, entity: type, selected_fields: frozenset) -> set[str]:
        """
        Determine foreign key fields required by AutoLoad (cached version)

        Args:
            entity: Entity class
            selected_fields: Set of selected field names (frozenset, for caching)

        Returns:
            Set of foreign key field names that need to be included

        Example:
        ─────────────────────────────────────────────────────────────────
        Scenario:
            UserEntity.__relationships__ = [
                Relationship(fk='id', target=list[PostEntity], name='posts')
            ]
            Query selects: {'posts'}

        Process:
            1. Iterate through relationships
            2. Find Relationship with name='posts'
            3. Extract fk='id'

        Output: {'id'}
        ─────────────────────────────────────────────────────────────────
        """
        fk_fields = set()

        entity_cfg = self.entity_map.get(entity)
        if not entity_cfg:
            return fk_fields

        for field_name in selected_fields:
            for rel in entity_cfg.relationships:
                if rel.name == field_name:
                    fk_fields.add(rel.fk)

        return fk_fields

    def _find_relationship(self, entity: type, field_name: str) -> Optional[Relationship]:
        """
        Find relationship for a given field name.

        Args:
            entity: Entity class
            field_name: Field name to search for

        Returns:
            Relationship object, or None if not found
        """
        entity_cfg = self.entity_map.get(entity)
        if not entity_cfg:
            return None

        for rel in entity_cfg.relationships:
            if rel.name == field_name:
                return rel

        return None
