"""Introspection support for the UseCase compose surface.

Two siblings:

- :func:`is_introspection_query` — root-field detector used by
  ``compose_query`` to reject (or by HTTP handlers to route) ``__schema``
  / ``__type`` queries. ``__typename`` is not introspection: it is a
  meta-field valid on any selection set.
- :func:`compose_introspect` — hand-builds the GraphQL introspection
  response by walking the app's cached ``compose_schema`` registry.
  Returns the standard ``{data, errors}`` envelope. GraphiQL-compatible.

These live separately from :mod:`compose` because the execution pipeline
in ``compose.py`` handles *data* queries only; introspection is a
parallel path that callers must dispatch to explicitly.
"""

from __future__ import annotations

from typing import Any

from pydantic_resolve.graphql.utils import is_introspection_query, parse_root_fields
from pydantic_resolve.use_case.compose import ComposeError
from pydantic_resolve.use_case.compose_schema import (
    render_introspection,
    render_type_by_name,
)


def compose_introspect(
    app: Any,
    query: str | None = None,
) -> dict[str, Any]:
    """Build a GraphQL introspection response for the app's compose schema.

    Args:
        app: :class:`UseCaseResources` instance. Reads ``app.compose_schema``
            (a ``{type_name: TypeInfo}`` registry built once at registration).
        query: GraphQL query string. Root fields are parsed from the AST:

            * ``__schema`` (or ``query is None``) → full introspection payload
            * ``__type(name: "X")`` → single type lookup
            * ``__typename`` → returns ``"Query"``

            Aliases on root fields are honored as response keys. Field
            selection inside ``__schema { ... }`` is not honored — GraphiQL
            only ever sends the canonical full query, so the entire schema
            is always returned.

    Returns:
        Standard GraphQL response envelope::

            {"data": {...}, "errors": None}

    Raises:
        ComposeError: If the schema registry is missing.
    """
    registry = getattr(app, "compose_schema", None)
    if registry is None:
        raise ComposeError(
            "App has no cached compose_schema; was it built via UseCaseManager?",
            "internal_error",
        )

    data: dict[str, Any] = {}

    if query is None:
        data["__schema"] = render_introspection(registry)
        return {"data": data, "errors": None}

    roots = parse_root_fields(query) or []
    for root in roots:
        if root.name == "__schema":
            data[root.response_key] = render_introspection(registry)
        elif root.name == "__type":
            type_name = root.arguments.get("name")
            if isinstance(type_name, str):
                data[root.response_key] = render_type_by_name(registry, type_name)
            else:
                data[root.response_key] = None
        elif root.name == "__typename":
            data[root.response_key] = "Query"

    return {"data": data, "errors": None}


__all__ = ["is_introspection_query", "compose_introspect"]
