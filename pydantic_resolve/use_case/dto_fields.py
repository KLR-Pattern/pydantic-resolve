"""Pydantic DTO field-surface helpers shared by compose schema and projection.

Output DTOs are described by ``model_fields`` plus ``model_computed_fields``
(``@computed_field`` properties are serialized by ``model_dump()`` / FastAPI
``response_model`` but absent from ``model_fields``). Fields marked
``Field(exclude=True)`` are omitted from that serialized surface.
"""

from __future__ import annotations

from typing import Any

from pydantic_resolve.utils.types import _resolve_function_type_hints


def computed_field_type(computed: Any) -> Any:
    """Return the annotation for a pydantic ``ComputedFieldInfo``.

    Pydantic 2.x exposes ``return_type``; fall back to the wrapped
    property's return hint if the attribute is missing or unresolved.
    """
    annotation = getattr(computed, "return_type", None)
    if annotation is not None:
        return annotation
    prop = getattr(computed, "wrapped_property", None)
    fget = getattr(prop, "fget", None)
    if fget is not None:
        hints = _resolve_function_type_hints(fget)
        return hints.get("return", str)
    return str
