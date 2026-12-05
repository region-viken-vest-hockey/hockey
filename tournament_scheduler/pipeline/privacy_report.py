"""Versioned sanitizer evidence; raw findings remain private to the report."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

POLICY_VERSION = "rvv-public-bundle-privacy/v1"


@dataclass
class PrivacyReport:
    included_files: list[str] = field(default_factory=list)
    excluded_files: list[dict[str, str]] = field(default_factory=list)
    redactions: list[dict[str, Any]] = field(default_factory=list)
    rewritten_links: list[dict[str, Any]] = field(default_factory=list)
    blocking_findings: list[dict[str, str]] = field(default_factory=list)
    acknowledged_findings: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy": POLICY_VERSION,
            "verdict": "blocked" if self.blocking_findings else "ok",
            "acknowledged_findings": self.acknowledged_findings,
            "included_files": list(self.included_files),
            "excluded_files": list(self.excluded_files),
            "redactions": list(self.redactions),
            "rewritten_links": list(self.rewritten_links),
            "blocking_findings": list(self.blocking_findings),
        }

    def write(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
