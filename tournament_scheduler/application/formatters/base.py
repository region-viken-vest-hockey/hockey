"""Base protocol and utilities for formatter adapters."""

from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.application.ports.destinations import PortCapabilities
from tournament_scheduler.application.ports.formats import (
    FormatterResult,
)


@runtime_checkable
class FormatterAdapter(Protocol):
    """Protocol for format adapters that transform a SeasonPlan into an artifact."""

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult: ...

    def capabilities(self) -> "PortCapabilities": ...


@dataclass(frozen=True)
class FormatterContext:
    """Context passed to formatters containing export-time parameters."""

    round_length_for_age_group: dict[str, int] | None = None
    ice_time_for_age_group: dict[str, int] | None = None
    decision_status: dict[str, Any] | None = None
    season_metadata: dict[str, Any] | None = None
    club: str | None = None
    public_export_context: dict[str, Any] | None = None
    pipeline_meta: dict[str, Any] | None = None
    calendars_path: str | None = None
    input_html_path: str | None = None
    manual_schedule_path: str | None = None
    changes_path: str | None = None
    history_url: str | None = None
    # Output files manifest for cross-linking (e.g., HTML download links)
    output_files: dict[str, str] | None = None
    # Locale for filename generation
    locale: str = "nb-NO"
    # ISO timestamp of export generation
    generated_at: str | None = None


def write_artifact_to_temp(result: FormatterResult) -> tuple[Path, str, int]:
    """Write formatter content to a temp file, return (path, sha256, size)."""
    with tempfile.NamedTemporaryFile(mode="w" if isinstance(result.content, str) else "wb", delete=False, suffix=f".{result.format.value}") as f:
        if isinstance(result.content, str):
            f.write(result.content)
        else:
            f.write(result.content)
        path = Path(f.name)
    content_bytes = path.read_bytes()
    sha256 = hashlib.sha256(content_bytes).hexdigest()
    size = len(content_bytes)
    return path, sha256, size


def write_artifacts_to_dir(
    artifacts: dict[str, FormatterResult], output_dir: Path
) -> dict[str, tuple[str, str, int]]:
    """Write all artifacts to output_dir, return mapping of name -> (path, sha256, size)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for name, result in artifacts.items():
        dest = output_dir / result.file_name
        content_bytes = result.content.encode("utf-8") if isinstance(result.content, str) else result.content
        dest.write_bytes(content_bytes)
        sha256 = hashlib.sha256(content_bytes).hexdigest()
        size = len(content_bytes)
        results[name] = (str(dest), sha256, size)
    return results