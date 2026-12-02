"""Offline local bundle / manual-share ZIP from one canonical revision (issue #985).

This is *not* publication. It never pushes, never touches Pages/WordPress and
never mutates canonical season state. Authority comes from the existing
boundaries, composed in order:

1. presentation-only regeneration (revision unchanged across the render,
   artifacts not overtaken, export parity PASS against that revision);
2. the stale-export readiness gate (a season that requires a fresh export is
   refused until the ordinary ``season export`` has been run);
3. the public Pages privacy sanitizer (``build_public_bundle``): filename
   allowlist, secret scan, XLSX safety inspection, contact/path redaction and
   disabled links to excluded files;
4. Norwegian-localized names with rewritten relative links, a dangling-link /
   remote-resource check and an atomic directory swap or ZIP install.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tournament_scheduler.application.canonical_season.presentation_regeneration import (
    run_presentation_only_regeneration,
)
from tournament_scheduler.application.destinations.zip_destination import ZipDestination, ZipWriteOptions
from tournament_scheduler.application.formatters.filenames import (
    Locale,
    get_localized_filename,
    parse_locale,
)
from tournament_scheduler.application.ports.destinations import DestinationKind, WriteArtifact
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.pipeline.export_parity import STATUS_PASS
from tournament_scheduler.pipeline.pages_bundle import build_public_bundle

MANIFEST_NAME = "bundle_manifest.json"
_LINK = re.compile(r'(?P<attr>href|src)=(?P<q>["\'])(?P<target>.*?)(?P=q)', re.IGNORECASE)
_REMOTE_SUBRESOURCE = re.compile(
    r'(?:src\s*=\s*["\']\s*(?:https?:)?//|<link[^>]+href\s*=\s*["\']\s*(?:https?:)?//|@import|url\(\s*["\']?\s*(?:https?:)?//)',
    re.IGNORECASE,
)


def localized_names(locale: Locale) -> dict[str, str]:
    """Canonical pipeline filename -> localized filename."""
    f = get_localized_filename
    return {
        "season_plan.html": f(Format.HTML, locale),
        "season_plan_report.html": f(Format.HTML, locale, "report"),
        "cancelled_tournaments.html": f(Format.HTML, locale, "cancelled"),
        "season_changes.html": f(Format.HTML, locale, "changes"),
        "manual_schedule.html": f(Format.HTML, locale, "manual_schedule"),
        "calendars.html": f(Format.HTML, locale, "calendars"),
        "input.html": f(Format.HTML, locale, "input"),
        "season_plan.ics": f(Format.ICS, locale),
        "season_plan.xlsx": f(Format.XLSX, locale),
        "season_plan.csv": f(Format.CSV, locale),
        "season_plan_overview.csv": f(Format.CSV, locale, "overview"),
        "season_plan_spond.xlsx": f(Format.Spond, locale),
        "season_plan_spond_games.xlsx": f(Format.Spond, locale, "schedule_attachment"),
    }


def _localize(root: Path, names: dict[str, str]) -> dict[str, str]:
    """Rename top-level files and rewrite every reference to them."""
    present = {old: new for old, new in names.items() if (root / old).is_file()}
    pattern = re.compile(
        r"(?<![\w./-])(" + "|".join(re.escape(n) for n in sorted(present, key=len, reverse=True)) + r")(?![\w-]|\.\w)"
    ) if present else None
    if pattern:
        for page in [*root.rglob("*.html"), *root.rglob("*.htm"), *root.rglob("*.js")]:
            text = page.read_text(encoding="utf-8")
            page.write_text(pattern.sub(lambda m: present[m.group(1)], text), encoding="utf-8")
    for old, new in present.items():
        (root / old).rename(root / new)
    return present


def check_offline_links(root: Path) -> list[str]:
    """Problems that would break the bundle offline: dangling/absolute links, remote subresources."""
    problems: list[str] = []
    for page in sorted([*root.rglob("*.html"), *root.rglob("*.htm")]):
        rel = page.relative_to(root).as_posix()
        text = page.read_text(encoding="utf-8")
        if _REMOTE_SUBRESOURCE.search(text):
            problems.append(f"{rel}: remote subresource")
        for m in _LINK.finditer(text):
            target = m.group("target").strip()
            if not target or target.startswith(("#", "mailto:", "tel:", "data:", "javascript:")):
                continue
            if re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", target, re.I):
                if m.group("attr").lower() == "src":
                    problems.append(f"{rel}: remote src {target}")
                continue  # outbound navigation is allowed; it is not needed offline
            if target.startswith("/"):
                problems.append(f"{rel}: root-absolute link {target}")
                continue
            path = (page.parent / target.split("#")[0].split("?")[0]).resolve()
            if not path.is_file() or root.resolve() not in path.parents:
                problems.append(f"{rel}: dangling link {target}")
    return problems


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _install_dir(staged: Path, target: Path) -> None:
    """Atomically replace *target* with *staged* (refusing foreign non-empty directories)."""
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"{target} exists and is not a directory")
        if any(target.iterdir()) and not (target / MANIFEST_NAME).is_file():
            raise ValueError(f"{target} is not empty and is not a previous bundle; choose another directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    holder = Path(tempfile.mkdtemp(prefix=f".{target.name}.new-", dir=target.parent))
    incoming = holder / "bundle"
    shutil.copytree(staged, incoming)
    old = holder / "old"
    try:
        if target.exists():
            os.replace(target, old)
        os.replace(incoming, target)
    except Exception:
        if old.exists() and not target.exists():
            os.replace(old, target)
        raise
    finally:
        shutil.rmtree(holder, ignore_errors=True)


def _write_zip(staged: Path, zip_path: Path, locale: Locale) -> list[str]:
    arts = tuple(
        WriteArtifact(
            name=p.relative_to(staged).as_posix(),
            media_type="application/octet-stream",
            sha256=_sha(p),
            size_bytes=p.stat().st_size,
            content=p.read_bytes(),
        )
        for p in sorted(staged.rglob("*"))
        if p.is_file()
    )
    res = ZipDestination().write(
        arts, destination=DestinationKind.ZIP, target=str(zip_path), options=ZipWriteOptions(locale=locale.value)
    )
    return list(res.failed_artifacts)


def _refused(report: dict[str, Any], *reasons: str) -> dict[str, Any]:
    report.update(status="refused", reasons=[*report.get("reasons", []), *reasons])
    return report


def build_local_bundle(
    *,
    season: str,
    read_canonical_revision: Callable[[], str],
    export: Callable[[], dict[str, Any]],
    requires_fresh_export: Callable[[], bool],
    approval_counts: Callable[[], dict[str, Any]] | None = None,
    output_dir: str | Path | None = None,
    zip_path: str | Path | None = None,
    locale: str = "nb-NO",
    allow_findings: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Build the offline bundle; ``status`` is ``ok`` or ``refused`` (nothing delivered)."""
    report: dict[str, Any] = {
        "season": season, "status": "refused", "reasons": [], "files": [],
        "publication": {"performed": False, "authorized": False},
    }
    if not output_dir and not zip_path:
        return _refused(report, "no destination: give an output directory and/or a zip path")
    loc = parse_locale(locale)
    if requires_fresh_export():
        return _refused(report, "stale_export: canonical state requires a fresh export; run `season export` first")

    regen = run_presentation_only_regeneration(
        season=season, read_canonical_revision=read_canonical_revision, export=export
    )
    report["canonical_revision"] = regen.get("canonical_revision_before")
    report["regeneration_status"] = regen["status"]
    if regen["status"] != STATUS_PASS:
        return _refused(report, *[f"{r['code']}: {r['message']}" for r in regen.get("reasons", [])] or
                        ["export parity did not pass"])

    with tempfile.TemporaryDirectory(prefix="rvv-local-bundle-") as tmp:
        staged = Path(tmp) / "bundle"
        sanitized = build_public_bundle(str(regen["export_dir"]), str(staged), allow_findings=allow_findings)
        if str(getattr(sanitized.status, "value", sanitized.status)) != "ok":
            return _refused(report, str(sanitized.summary), *sanitized.problems)
        renamed = _localize(staged, localized_names(loc))
        problems = check_offline_links(staged)
        if problems:
            return _refused(report, *problems)
        files = {p.relative_to(staged).as_posix(): p for p in sorted(staged.rglob("*")) if p.is_file()}
        (staged / MANIFEST_NAME).write_text(json.dumps({
            "season": season,
            "canonical_revision": report["canonical_revision"],
            "export_fingerprint": regen.get("export_fingerprint"),
            "locale": loc.value,
            "renamed": renamed,
            "approvals": approval_counts() if approval_counts else None,
            "files": {n: {"sha256": _sha(p), "size": p.stat().st_size} for n, p in files.items()},
            "publication": {"performed": False},
        }, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        report["files"] = sorted([*files, MANIFEST_NAME])
        try:
            if output_dir:
                _install_dir(staged, Path(output_dir))
                report["output_dir"] = str(output_dir)
            if zip_path:
                failed = _write_zip(staged, Path(zip_path), loc)
                if failed:
                    return _refused(report, f"zip write failed for: {', '.join(failed)}")
                report["zip_path"] = str(zip_path)
        except (OSError, ValueError) as exc:
            return _refused(report, str(exc))
    report["status"] = "ok"
    return report
