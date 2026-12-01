"""ZIP destination adapter for self-contained manual sharing bundles."""

from __future__ import annotations

import hashlib
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tournament_scheduler.application.ports.destinations import (
    DestinationKind,
    WriteArtifact,
    WriteResult,
)
from tournament_scheduler.application.ports.common import PortCapabilities


class DestinationKind(str):
    LOCAL_DIRECTORY = "local"
    GITHUB_PAGES = "github_pages"
    WORDPRESS = "wordpress"
    ZIP = "zip"


ZIP_FEATURES = frozenset({"zip_write", "dry_run", "parity_check", "self_contained"})


def zip_capabilities(adapter_id: str, *, features: frozenset[str] | None = None) -> PortCapabilities:
    unknown = (features or ZIP_FEATURES) - ZIP_FEATURES
    if unknown:
        raise ValueError(f"unknown zip port features: {sorted(unknown)}")
    return PortCapabilities(adapter_id=adapter_id, features=frozenset(features or ZIP_FEATURES))


@dataclass(frozen=True)
class ZipWriteOptions:
    """Options for ZIP destination writes."""
    dry_run: bool = False
    atomic: bool = True
    create_parents: bool = True
    parity_check: bool = True
    include_readme: bool = True
    locale: str = "nb-NO"  # Norwegian Bokmål


class ZipDestination:
    """Destination adapter for writing a self-contained ZIP bundle for manual sharing."""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        self._base_dir = Path(base_dir) if base_dir else None
        self._adapter_id = "zip-destination"

    def capabilities(self) -> PortCapabilities:
        return zip_capabilities(self._adapter_id)

    def write(
        self,
        artifacts: tuple[WriteArtifact, ...],
        *,
        destination: DestinationKind,
        target: str,
        options: ZipWriteOptions | None = None,
    ) -> WriteResult:
        """Write artifacts to a ZIP file for manual sharing."""
        if destination != DestinationKind.ZIP:
            raise ValueError(f"ZipDestination only supports {DestinationKind.ZIP}")

        opts = options or ZipWriteOptions()
        if target:
            target_path = Path(target)
        elif self._base_dir is not None:
            target_path = self._base_dir / "season_bundle.zip"
        else:
            raise ValueError("ZipDestination needs an explicit target path or base_dir")

        if opts.dry_run:
            return WriteResult(
                destination=destination,
                target=str(target_path),
                artifacts_written=tuple(a.name for a in artifacts),
                failed_artifacts=(),
            )

        target_path.parent.mkdir(parents=opts.create_parents, exist_ok=True)

        written = []
        failed = []

        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", delete=False, suffix=".zip", dir=target_path.parent
            ) as tmp:
                tmp_path = Path(tmp.name)

            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for artifact in artifacts:
                    try:
                        content_bytes = artifact.content if isinstance(artifact.content, bytes) else artifact.content.encode("utf-8")
                        
                        # Verify parity if requested
                        if opts.parity_check:
                            actual_hash = hashlib.sha256(content_bytes).hexdigest()
                            if actual_hash != artifact.sha256:
                                raise ValueError(f"Parity check failed for {artifact.name}: expected {artifact.sha256}, got {actual_hash}")

                        # Write to ZIP
                        zf.writestr(artifact.name, content_bytes)
                        written.append(artifact.name)
                    except Exception as e:
                        failed.append(artifact.name)
                        print(f"Failed to write {artifact.name} to ZIP: {e}")

                # Add README if requested
                if opts.include_readme and written:
                    readme_content = self._generate_readme(written, opts.locale)
                    zf.writestr("README.md", readme_content.encode("utf-8"))
                    written.append("README.md")

            # Never install a partial bundle: a failed artifact leaves any
            # previous bundle untouched and removes the temp file.
            if failed:
                tmp_path.unlink(missing_ok=True)
            elif opts.atomic:
                tmp_path.replace(target_path)
            else:
                target_path.write_bytes(tmp_path.read_bytes())

        except Exception as e:
            failed = [a.name for a in artifacts]
            print(f"Failed to create ZIP bundle: {e}")
            if tmp_path.exists():
                tmp_path.unlink()

        return WriteResult(
            destination=destination,
            target=str(target_path),
            artifacts_written=tuple(written),
            failed_artifacts=tuple(failed),
        )

    def _generate_readme(self, artifacts: list[str], locale: str) -> str:
        """Generate a README.md for the bundle."""
        if locale.startswith("nb") or locale.startswith("no"):
            return self._readme_nb(artifacts)
        return self._readme_en(artifacts)

    def _readme_nb(self, artifacts: list[str]) -> str:
        """Norwegian README."""
        lines = [
            "# Sesongplan-pakke for manuell deling",
            "",
            "Denne ZIP-pakken inneholder en komplett, selvstendig sesongplan som kan",
            "deles manuelt eller lastes opp til WordPress via iframe.",
            "",
            "## Innhold",
            "",
        ]
        for art in sorted(artifacts):
            lines.append(f"- `{art}`")
        lines.extend([
            "",
            "## Bruk",
            "",
            "1. Pakk ut ZIP-filen til en mappe",
            "2. Åpne `sesjonplan.html` i en nettleser for å se sesongplanen",
            "3. For WordPress: last opp hele mappen til webserver og embed via iframe",
            "",
            "## Filnavn",
            "",
            "Filnavnene er på norsk for enkel gjenkjenning:",
            "- `sesjonplan.html` – hovedvisning av sesongplanen",
            "- `sesjonplan_rapport.html` – diagnostisk rapport",
            "- `sesjonplan.xlsx` – Excel-arbeidsbok",
            "- `sesjonplan.csv` – spilloversikt",
            "- `sesjonplan.ics` – kalenderfeed",
            "- `avlyste_turneringer.html` – oversikt over avlyste turneringer (hvis relevant)",
            "- `manuell_oppfolging.html` – turneringer som krever manuell booking",
            "",
            "## Tekniske detaljer",
            "",
            "- Alle lenker er relative (fungerer fra hvilken som helst mappe)",
            "- Ingen eksterne avhengigheter (fungerer offline)",
            "- Iframe-sikker: navbar skjules automatisk ved embedding",
            "- Personvern: kun offentlige data er inkludert",
            "",
            "---",
            "",
            "*Generert av RVV Miniputt turneringsscheduler*",
        ])
        return "\n".join(lines)

    def _readme_en(self, artifacts: list[str]) -> str:
        """English README."""
        lines = [
            "# Season Plan Bundle for Manual Sharing",
            "",
            "This ZIP package contains a complete, self-contained season plan that can",
            "be shared manually or uploaded to WordPress via iframe.",
            "",
            "## Contents",
            "",
        ]
        for art in sorted(artifacts):
            lines.append(f"- `{art}`")
        lines.extend([
            "",
            "## Usage",
            "",
            "1. Extract the ZIP file to a folder",
            "2. Open `season_plan.html` in a browser to view the season plan",
            "3. For WordPress: upload the entire folder to a web server and embed via iframe",
            "",
            "## Technical Details",
            "",
            "- All links are relative (work from any folder)",
            "- No external dependencies (works offline)",
            "- Iframe-safe: navbar auto-hides when embedded",
            "- Privacy: only public data included",
            "",
            "---",
            "",
            "*Generated by RVV Miniputt Tournament Scheduler*",
        ])
        return "\n".join(lines)


def create_zip_bundle(
    artifacts: dict[str, bytes],
    output_path: str | Path,
    *,
    locale: str = "nb-NO",
    include_readme: bool = True,
) -> Path:
    """Convenience function to create a ZIP bundle from artifact name->bytes mapping."""
    import hashlib

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in artifacts.items():
            zf.writestr(name, content)
        if include_readme:
            readme = ZipDestination()._generate_readme(list(artifacts.keys()), locale)
            zf.writestr("README.md", readme.encode("utf-8"))

    return output_path