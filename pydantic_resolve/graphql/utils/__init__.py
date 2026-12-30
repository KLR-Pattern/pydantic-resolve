"""GraphQL utilities."""

from __future__ import annotations

from graphql import BREAK, GraphQLSyntaxError, Visitor, parse, visit

from pydantic_resolve.graphql.utils.root_fields import RootField, parse_root_fields

__all__ = [
    "RootField",
    "group_type_name",
    "parse_root_fields",
    "is_introspection_query",
    "contains_field",
]


def group_type_name(entity_name: str, group_suffix: str) -> str:
    """Return the group OBJECT type name an entity's operations live on.

    Under the grouped layout each entity's ``@query`` / ``@mutation`` methods
    become the fields of a ``{Entity}Query`` / ``{Entity}Mutation`` type.
    Centralizing the formula keeps the SDL generator, the introspection
    generator, and the executor's error messages from drifting apart.

    Args:
        entity_name: The owning entity class name (also the root mount field).
        group_suffix: ``"Query"`` or ``"Mutation"``.

    Examples:
        >>> group_type_name("User", "Query")
        'UserQuery'
        >>> group_type_name("Post", "Mutation")
        'PostMutation'
    """
    return f"{entity_name}{group_suffix}"


# ``__schema`` / ``__type`` are the only meta-fields valid at the query
# root operation type — selecting either routes the document to the
# introspection handler. ``__typename`` is a regular meta-field valid on
# any composite type and must never trigger that route.
_ROOT_INTROSPECTION_FIELDS = frozenset({"__schema", "__type"})


def is_introspection_query(query: str) -> bool:
    """Detect root-level introspection fields (``__schema`` / ``__type``).

    Only the operation's root selection set counts, with root-level
    fragment spreads expanded. ``__typename`` is deliberately NOT treated
    as introspection — it is valid on any selection set and is resolved as
    a normal meta-field by the executor.

    Invalid documents return False so the normal query parser can report the
    syntax error instead of dispatching them to the introspection handler.
    """
    if not query or not any(name in query for name in _ROOT_INTROSPECTION_FIELDS):
        return False
    roots = parse_root_fields(query)
    if not roots:
        return False
    return any(field.name in _ROOT_INTROSPECTION_FIELDS for field in roots)


class _FieldNameVisitor(Visitor):
    def __init__(self, field_name: str) -> None:
        super().__init__()
        self.field_name = field_name
        self.found = False

    def enter_field(self, node, *_args):
        if node.name.value == self.field_name:
            self.found = True
            return BREAK


def contains_field(query: str, field_name: str) -> bool:
    """True when the document selects ``field_name`` anywhere (AST-level).

    Matching is by real field name, so string literals, comments, aliases
    and operation names never count. Invalid documents return False.
    """
    if not query or field_name not in query:
        return False
    try:
        document = parse(query)
    except GraphQLSyntaxError:
        return False
    visitor = _FieldNameVisitor(field_name)
    visit(document, visitor)
    return visitor.found
