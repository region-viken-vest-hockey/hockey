"""Progress lines from planning and export code.

They go to stderr. Stdout belongs to the command's own result, which ``--json`` callers parse.
"""

from __future__ import annotations

import sys


def report_progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


__all__ = ["report_progress"]
