"""Local directory destination adapter."""

from __future__ import annotations

import hashlib
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tournament_scheduler.application.ports.destinations import (
    DestinationKind,
    WriteArtifact,
    WriteResult,
    local_capabilities,
)
from tournament_scheduler.application.ports.common import PortCapabilities

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LocalWriteOptions:
    """Options for local destination writes."""
    dry_run: bool = False
    atomic: bool = True
    create_parents: bool = True
    parity_check: bool = True


class LocalDestination:
    """Destination adapter for writing to a local directory."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir)
        self._adapter_id = "local-destination"

    def capabilities(self) -> PortCapabilities:
        return local_capabilities(self._adapter_id)

    def write(
        self,
        artifacts: tuple[WriteArtifact, ...],
        *,
        destination: DestinationKind,
        target: str,
        options: LocalWriteOptions | None = None,
    ) -> WriteResult:
        """Write artifacts to a local directory."""
        if destination != DestinationKind.LOCAL_DIRECTORY:
            raise ValueError(f"LocalDestination only supports {DestinationKind.LOCAL_DIRECTORY}")

        opts = options or LocalWriteOptions()
        target_path = Path(target) if target else self._base_dir

        if opts.dry_run:
            # Dry run: just return what would be written
            return WriteResult(
                destination=destination,
                target=str(target_path),
                artifacts_written=tuple(a.name for a in artifacts),
                failed_artifacts=(),
            )

        target_path.mkdir(parents=opts.create_parents, exist_ok=True)

        written = []
        failed = []

        for artifact in artifacts:
            staged: Path | None = None
            try:
                dest_file = target_path / artifact.name

                if opts.atomic:
                    # Write to temp file then move atomically
                    with tempfile.NamedTemporaryFile(
                        mode="wb", delete=False, dir=target_path, prefix=f".{artifact.name}.tmp."
                    ) as tmp:
                        staged = Path(tmp.name)
                        tmp.write(artifact.content)
                    staged.replace(dest_file)
                else:
                    dest_file.write_bytes(artifact.content)

                # Verify parity if requested
                if opts.parity_check:
                    actual_hash = hashlib.sha256(dest_file.read_bytes()).hexdigest()
                    if actual_hash != artifact.sha256:
                        raise ValueError(f"Parity check failed for {artifact.name}: expected {artifact.sha256}, got {actual_hash}")

                written.append(artifact.name)
            except Exception as e:
                failed.append(artifact.name)
                # Log but continue with other artifacts
                logger.warning("Failed to write %s: %s", artifact.name, e)
            finally:
                if staged is not None:
                    staged.unlink(missing_ok=True)

        return WriteResult(
            destination=destination,
            target=str(target_path),
            artifacts_written=tuple(written),
            failed_artifacts=tuple(failed),
        )

    def write_export_bundle(
        self,
        artifacts: dict[str, bytes],
        target: str | Path,
        *,
        manifest: dict[str, Any] | None = None,
        options: LocalWriteOptions | None = None,
    ) -> WriteResult:
        """Convenience method to write a dict of name->bytes as an export bundle."""
        opts = options or LocalWriteOptions()
        target_path = Path(target) if target else self._base_dir

        if opts.dry_run:
            return WriteResult(
                destination=DestinationKind.LOCAL_DIRECTORY,
                target=str(target_path),
                artifacts_written=tuple(artifacts.keys()),
                failed_artifacts=(),
            )

        target_path.mkdir(parents=opts.create_parents, exist_ok=True)

        write_artifacts = []
        for name, content in artifacts.items():
            sha256 = hashlib.sha256(content).hexdigest()
            # Determine mime type from extension
            ext = Path(name).suffix.lower()
            mime_map = {
                ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ".csv": "text/csv",
                ".ics": "text/calendar",
                ".html": "text/html",
                ".json": "application/json",
            }
            mime_type = mime_map.get(ext, "application/octet-stream")
            write_artifacts.append(WriteArtifact(
                name=name,
                media_type=mime_type,
                sha256=sha256,
                size_bytes=len(content),
                content=content,
            ))

        return self.write(
            tuple(write_artifacts),
            destination=DestinationKind.LOCAL_DIRECTORY,
            target=str(target_path),
            options=opts,
        )