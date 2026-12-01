"""Script-safe JSON serialization for inline ``<script>`` data."""

from __future__ import annotations

import json
from typing import Any


def script_json(value: Any) -> str:
    """Serialize *value* as JSON that is safe inside an inline ``<script>``.

    ``<``, ``>``, ``&`` and the JS line separators are emitted as ``\\uXXXX``
    escapes, so data such as ``</script>`` or ``<!--`` can never terminate or
    alter the script element. The result is still valid JSON/JS with identical
    decoded values.
    """
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
