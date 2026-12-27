"""What one publish would change on the public site, compared with what is live now.

The live side is the exact ``/latest/`` tree of the refreshed Pages branch and the new
side is the sanitized bundle, so this is what visitors would see change. Tournament
facts come from the canonical delta between the two export manifests, like in
``season export-diff``; the data in the season page is used only when a manifest is
missing. Nothing here publishes or writes to the season.

``code`` identifies the comparison: it changes when the bundle, the live season or a
reported difference changes, so a confirmation never covers anything that was not shown.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.publication.export_diff import ExportDiffError, tournament_data_delta
from tournament_scheduler.publication.export_diff.compare import compare_artifact
from tournament_scheduler.publication.export_diff.resolve import PUBLISHED, resolve_export
from tournament_scheduler.publication.export_lifecycle import publication_history_root, read_export_manifest

from . import pages_publish
from .pages_git import PagesPublishError, git, git_bytes

CHANGES_KEY = "publish_changes"
_POINTER = f"latest/{pages_publish.SEASON_POINTER_NAME}"
_SEASON_PAGE = "season_plan.html"
_PAGE_FIELD = re.compile(r"^TOURNAMENTS\[(?P<id>[^\]]+)\]\.(?P<field>\w+)$")
_PAGE_FACTS = {
    "d": "date", "ts": "start_time", "te": "end_time", "a": "arena", "h": "host_club", "g": "age_group",
}
_PAGE_BOOKING = "bac"


class PublishChangesError(RuntimeError):
    """The live publication cannot be read, so the changes are unknown."""


def _live_ref(repo_root: str, *, remote: str, branch: str, push: bool) -> str | None:
    """The commit that holds the live site, or ``None`` when nothing has been published yet."""

    if push and pages_publish._remote_url(repo_root, remote):
        listed = git(["ls-remote", "--exit-code", "--heads", remote, branch], cwd=repo_root)
        if listed.returncode == 2:
            return None
        ref = pages_publish._refresh_and_resolve_ref(repo_root, remote=remote, branch=branch)
        if listed.returncode != 0 or ref is None:
            raise PublishChangesError(f"kunne ikke hente '{branch}' fra '{remote}'")
    else:
        candidates = (branch, f"{remote}/{branch}")
        ref = next((name for name in candidates if pages_publish._commit_ref_exists(repo_root, name)), None)
        if ref is None:
            return None
    # FETCH_HEAD moves with the next fetch.
    return git(["rev-parse", f"{ref}^{{commit}}"], cwd=repo_root).stdout.strip()


def _live_bytes(repo_root: str, commit: str, rel: str) -> bytes | None:
    shown = git_bytes(["show", f"{commit}:{rel}"], cwd=repo_root)
    return shown.stdout if shown.returncode == 0 else None


def _pointer(repo_root: str, commit: str | None) -> dict[str, Any]:
    raw = _live_bytes(repo_root, commit, _POINTER) if commit else None
    try:
        value = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _tournament_data(export_dir: str, repo_dir: str, pointer: Mapping[str, Any]) -> dict[str, Any]:
    new = read_export_manifest(export_dir) or {}
    season = str(new.get("canonical_season") or "")
    if not season:
        return {"status": "not_determinable", "reason": "eksporten har ikke noe sesongmanifest"}
    try:
        _directory, published = resolve_export(
            PUBLISHED,
            season=season,
            export_root=publication_history_root(Path(repo_dir) / "season"),
            pages_season_pointer=lambda: dict(pointer) or None,
        )
    except ExportDiffError as exc:
        return {"status": "not_determinable", "reason": str(exc)}
    return {**tournament_data_delta(published, new), "published": published, "new": new}


def _facts(manifest: Mapping[str, Any], tournament_id: str) -> Mapping[str, Any]:
    entry = (manifest.get("schedule_projection") or {}).get(tournament_id)
    return entry if isinstance(entry, Mapping) else {}


def _row(tournament_id: str, facts: Mapping[str, Any], change: str, **values: Any) -> dict[str, Any]:
    known = {name: facts.get(name) for name in ("date", "age_group", "host_club")}
    return {"id": tournament_id, **known, "change": change, **values}


def _canonical_rows(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    delta = data.get("delta") or {}
    old, new = data.get("published") or {}, data.get("new") or {}
    rows = [_row(tid, _facts(new, tid), "added") for tid in delta.get("added_tournament_ids", [])]
    rows += [_row(tid, _facts(old, tid), "removed") for tid in delta.get("removed_tournament_ids", [])]
    for change in delta.get("field_changes", []):
        tid = change["tournament_id"]
        for name, values in change["fields"].items():
            rows.append(_row(tid, _facts(old, tid), name, before=values["before"], after=values["after"]))
    return rows


def _page_rows(differences: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Tournament facts and booking states that differ in the data of the season page."""

    facts: list[dict[str, Any]] = []
    bookings: list[dict[str, Any]] = []
    for item in differences:
        match = _PAGE_FIELD.match(item["at"])
        if match is None:
            continue
        before, after = (json.loads(item[side]) if item[side] is not None else None for side in ("before", "after"))
        row = {"id": match["id"], "before": before, "after": after}
        if match["field"] == _PAGE_BOOKING:
            bookings.append(row)
        elif match["field"] in _PAGE_FACTS:
            facts.append(_row(match["id"], {}, _PAGE_FACTS[match["field"]], before=before, after=after))
    return facts, bookings


def _page_entry(rel: str, compared: Mapping[str, Any]) -> dict[str, Any]:
    name = rel.removeprefix("latest/")
    if compared["status"] != "changed":
        return {"path": name, "change": "appearance" if compared.get("appearance_differs") else "metadata"}
    summary = compared.get("summary") or {}
    values = summary.get("data") or (summary if "changed" in summary else {})
    return {
        "path": name,
        "change": "content",
        "values": sum(values.get(kind, 0) for kind in ("changed", "added", "removed")),
        "lines_removed": summary.get("removed", 0) if "changed" not in summary else 0,
        "lines_added": summary.get("added", 0) if "changed" not in summary else 0,
        "appearance_differs": bool(compared.get("appearance_differs")),
    }


def _compare_pages(
    repo_root: str, commit: str, bundle_dir: Path, updated: list[str], *, data_clean: bool
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return one entry for each updated public file, and the differences in the season page data."""

    entries: list[dict[str, Any]] = []
    season_page: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="rvv-live-") as scratch:
        for rel in updated:
            name = rel.removeprefix("latest/")
            source = bundle_dir / name
            if not source.is_file():
                # A generated index.html is a copy of the season page, which has its own entry.
                continue
            live = Path(scratch) / name
            live.parent.mkdir(parents=True, exist_ok=True)
            live.write_bytes(_live_bytes(repo_root, commit, rel) or b"")
            compared = compare_artifact(live, source, name, tournament_data_clean=data_clean, sample_limit=None)
            if name == _SEASON_PAGE:
                season_page = ((compared.get("summary") or {}).get("data") or {}).get("samples", [])
            entries.append(_page_entry(rel, compared))
    return entries, season_page


def build_publish_changes(
    *, bundle_dir: str, export_dir: str, repo_dir: str, branch: str, remote: str, push: bool, bundle_fingerprint: str
) -> dict[str, Any]:
    """Compare the public bundle with the live site; raises :class:`PublishChangesError` if that is impossible."""

    try:
        repo_root = pages_publish._require_git_repo_root(repo_dir)
    except PagesPublishError as exc:
        raise PublishChangesError(str(exc)) from exc
    commit = _live_ref(repo_root, remote=remote, branch=branch, push=push)
    files = pages_publish.diff_latest(bundle_dir, repo_dir=repo_dir, branch=branch, compare_ref=commit or "")
    updated = [rel for rel in files["update"] if rel != _POINTER]
    pointer = _pointer(repo_root, commit)

    data = _tournament_data(export_dir, repo_dir, pointer)
    pages: list[dict[str, Any]] = []
    season_page: list[dict[str, Any]] = []
    if commit:
        pages, season_page = _compare_pages(
            repo_root, commit, Path(bundle_dir), updated, data_clean=data["status"] == "unchanged"
        )
    page_facts, bookings = _page_rows(season_page)
    determinable = data["status"] != "not_determinable"
    for kind, change in (("add", "added"), ("remove", "removed")):
        pages += [{"path": rel.removeprefix("latest/"), "change": change} for rel in files[kind] if rel != _POINTER]

    changes: dict[str, Any] = {
        "first_publication": commit is None,
        "published_run_id": pointer.get("run_id"),
        "export": Path(export_dir).name,
        "tournaments": {
            "status": data["status"],
            "reason": data.get("reason"),
            "summary": data.get("summary"),
            "rows": _canonical_rows(data) if determinable else page_facts,
        },
        "bookings": bookings,
        "pages": sorted(pages, key=lambda entry: entry["path"]),
    }
    identity = {"changes": changes, "bundle": bundle_fingerprint, "live": pointer}
    changes["code"] = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:10]
    # An interrupted publication is completed by running it again; its content is already public.
    changes["already_public"] = not pages and pointer.get("bundle_fingerprint") == bundle_fingerprint
    return changes


__all__ = ["CHANGES_KEY", "PublishChangesError", "build_publish_changes"]
