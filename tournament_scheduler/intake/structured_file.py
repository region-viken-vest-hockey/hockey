"""Read a JSON or YAML file into plain data, with Norwegian error messages.

Only the older structured roster files use this. ``input.xlsx`` is the supported input.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore

    YAML_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only when pyyaml is missing
    yaml = None
    YAML_AVAILABLE = False


def load_structured_file(path: str, *, error: type[ValueError], description: str) -> Any:
    """Parse *path* by its extension. Every problem is raised as *error*."""
    file = Path(path)
    if not file.is_file():
        raise error(f"Fant ikke {description}: {path}")
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() in {".yaml", ".yml"}:
        if yaml is None:
            raise error(
                f"Kan ikke lese YAML-fil '{path}': pakken 'pyyaml' er ikke installert. "
                "Installer 'pyyaml', eller bruk en JSON-konfigurasjonsfil i stedet."
            )
        try:
            return yaml.safe_load(text) or {}
        except yaml.YAMLError as exc:
            raise error(f"Klarte ikke å tolke YAML-filen '{path}': {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise error(f"Klarte ikke å tolke JSON-filen '{path}': {exc}") from exc


__all__ = ["YAML_AVAILABLE", "load_structured_file"]
