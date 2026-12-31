"""One parse per source file per test process, for the architecture guards."""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=None)
def parsed_source(path: Path) -> ast.Module:
    """Return the syntax tree of *path*. It is shared, so callers only read it.

    Only for files of this repository, which do not change while tests run.
    """
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
