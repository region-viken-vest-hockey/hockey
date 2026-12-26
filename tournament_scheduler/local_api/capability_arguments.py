"""Check capability arguments against the small JSON-schema subset the profile uses."""

from __future__ import annotations

from typing import Any, Mapping

_TYPES: dict[str, type] = {"string": str, "boolean": bool, "array": list, "object": dict, "integer": int}


def argument_problems(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> list[str]:
    """Every missing, unknown or wrongly typed argument, in a stable order."""
    properties: Mapping[str, Any] = schema.get("properties") or {}
    problems = [f"{name} is required" for name in schema.get("required") or [] if name not in arguments]
    for name in sorted(arguments):
        spec, value = properties.get(name), arguments[name]
        if spec is None:
            problems.append(f"{name} is not an argument of this capability")
        elif not isinstance(value, _TYPES[spec["type"]]) or (spec["type"] == "integer" and isinstance(value, bool)):
            problems.append(f"{name} must be of type {spec['type']}")
        elif "enum" in spec and value not in spec["enum"]:
            problems.append(f"{name} must be one of: {', '.join(spec['enum'])}")
        elif spec["type"] == "array" and not (
            spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", len(value))
            and all(isinstance(item, _TYPES[spec["items"]["type"]]) for item in value)
        ):
            problems.append(f"{name} must hold {spec.get('minItems', 0)} to {spec.get('maxItems')} items "
                            f"of type {spec['items']['type']}")
        elif spec["type"] == "array" and spec["items"]["type"] == "object":
            for position, item in enumerate(value, start=1):
                problems.extend(f"{name} {position}: {problem}" for problem in argument_problems(spec["items"], item))
    return problems
