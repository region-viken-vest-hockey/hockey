"""Replace the registered-team list with the complete list in a CSV file.

The plan is made without writing. Applying it needs the token from the reviewed plan, which
covers the file, the current list and its owner, so nothing else than the reviewed change is saved.
A published season is never touched: it has its own team list and its own commands.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tournament_scheduler.clubs.registry import CLUB_REGISTRY, canonicalize_club_name
from tournament_scheduler.pipeline.registered_teams import (
    RegisteredTeamsValidationError,
    build_registered_teams_payload,
    canonical_header,
    normalize_value,
)

from .registration_source import (
    COLUMNS,
    FILE,
    SHAREPOINT,
    STATE_FILE_NAME,
    RegistrationSourceError,
    check_snapshot,
    file_state,
    parse_state,
    require_owner,
    sharepoint_state,
    source_of,
    state_bytes,
)
from .roster_loader import is_supported_age_group

Team = tuple[str, str, str]


@dataclass(frozen=True)
class SourceChange:
    """One reviewed change of the list, of its owner, or of both."""

    list_path: Path
    csv_bytes: bytes
    state: dict[str, Any]
    report: dict[str, Any]


def _read_teams(path: Path) -> list[Team]:
    """Return every row of *path*, or refuse the whole file and name each bad row."""
    try:
        reader = csv.reader(path.read_bytes().decode("utf-8-sig").splitlines(), strict=True)
        headers = [canonical_header(header) for header in next(reader, [])]
        rows = [(reader.line_num, cells) for cells in reader if any(cell.strip() for cell in cells)]
        _check_shape(headers, rows)
        build_registered_teams_payload(path)
    except RegisteredTeamsValidationError as exc:
        raise RegistrationSourceError("invalid_file", "\n".join(exc.errors)) from exc
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise RegistrationSourceError("invalid_file", f"cannot read {path}: {exc}") from exc
    if not rows:
        raise RegistrationSourceError("invalid_file", f"{path} has no teams")
    teams: list[Team] = []
    errors: list[str] = []
    seen: dict[Team, int] = {}
    for number, cells in rows:
        row = dict(zip(headers, map(normalize_value, cells)))
        club, label, age_group = (row[column] for column in COLUMNS)
        # A cooperative team is registered as "Club A/Club B".
        clubs = sorted(canonicalize_club_name(part.strip()) for part in club.split("/"))
        unknown = [name for name in clubs if name not in CLUB_REGISTRY]
        if unknown:
            errors.append(f"Rad {number}: ukjent klubb '{club}'.")
        if not is_supported_age_group(age_group):
            errors.append(f"Rad {number}: ukjent aldersgruppe '{age_group}'.")
        first = seen.setdefault(("/".join(clubs), label.casefold(), age_group.casefold()), number)
        if first != number:
            errors.append(f"Rad {number}: samme lag som rad {first} ({club} / {label} / {age_group}).")
        teams.append((club, label, age_group))
    if errors:
        raise RegistrationSourceError("invalid_file", "\n".join(errors))
    return teams


def _check_shape(headers: list[str], rows: list[tuple[int, list[str]]]) -> None:
    """Refuse a file where a value cannot be tied to one column."""
    errors = [f"Kolonnen '{column}' finnes flere ganger." for column in COLUMNS if headers.count(column) > 1]
    errors += [
        f"Rad {number}: {len(cells)} felt, men filen har {len(headers)} kolonner."
        for number, cells in rows if len(cells) != len(headers)
    ]
    if errors:
        raise RegistrationSourceError("invalid_file", "\n".join(errors))


def _to_csv(teams: list[Team]) -> bytes:
    """The same bytes as the SharePoint import writes for the same teams."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows([COLUMNS, *teams])
    return buffer.getvalue().encode("utf-8")


def _current(list_path: Path) -> tuple[bytes | None, dict[str, Any]]:
    state_path = list_path.with_name(STATE_FILE_NAME)
    csv_bytes = list_path.read_bytes() if list_path.exists() else None
    return csv_bytes, parse_state(state_path.read_bytes()) if state_path.exists() else {}


def _token(*parts: Any) -> str:
    return "rl-" + hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def _digest(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _named(teams: set[Team]) -> list[dict[str, str]]:
    return [dict(zip(COLUMNS, team)) for team in sorted(teams)]


def plan_import(
    source: str | Path, list_path: str | Path, *, supplied_by: str, take_over: bool = False
) -> SourceChange:
    """Compare *source* with the current list. ``take_over`` lets a file replace another source."""
    source, list_path = Path(source), Path(list_path)
    if not supplied_by.strip():
        raise RegistrationSourceError("missing_supplier", "say who supplied the file")
    csv_bytes = _to_csv(_read_teams(source))
    current_csv, current_state = _current(list_path)
    if not take_over:
        require_owner(current_state, FILE)
    if current_csv is not None and current_csv != csv_bytes:
        if not current_state:
            raise RegistrationSourceError(
                "unrecorded_edit", f"{list_path} has no recorded source; import that list first, or move it away"
            )
        check_snapshot(current_state, current_csv)
    owner = source_of(current_state)[0] if current_state else None
    before = _parse(current_csv)
    after = _parse(csv_bytes)
    changed = current_csv != csv_bytes or owner != FILE
    if not changed:
        changed = current_state.get("csv_sha256") != _digest(csv_bytes)
    state = file_state(
        csv_bytes, current=current_state, file_name=source.name, supplied_by=supplied_by.strip(),
        recorded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    ) if changed else current_state
    return SourceChange(list_path, csv_bytes, state, {
        "list": str(list_path), "source_before": owner, "source_after": FILE, "changed": changed,
        "teams_before": len(before), "teams_after": len(after),
        "added": _named(after - before), "removed": _named(before - after),
        "reviewed_token": _token(FILE, _digest(csv_bytes), _digest(current_csv), current_state, supplied_by.strip()),
    })


def plan_return_to_sharepoint(list_path: str | Path) -> SourceChange:
    """Let the next SharePoint sync replace a list that came from a file. The teams stay as they are."""
    list_path = Path(list_path)
    csv_bytes, state = _current(list_path)
    if csv_bytes is None or not state:
        raise RegistrationSourceError("missing_file", f"{list_path} has no recorded list")
    check_snapshot(state, csv_bytes)
    owner = source_of(state)[0]
    changed = owner != SHAREPOINT
    count = len(_parse(csv_bytes))
    return SourceChange(list_path, csv_bytes, sharepoint_state(state) if changed else state, {
        "list": str(list_path), "source_before": owner, "source_after": SHAREPOINT, "changed": changed,
        "teams_before": count, "teams_after": count, "added": [], "removed": [],
        "reviewed_token": _token(SHAREPOINT, _digest(csv_bytes), state),
    })


def apply_change(change: SourceChange, reviewed_token: str | None) -> None:
    """Save *change* if it is the one that was reviewed."""
    if reviewed_token != change.report["reviewed_token"]:
        raise RegistrationSourceError(
            "not_reviewed", "the file, the current list or its source is not the one that was reviewed; run --dry-run again"
        )
    if not change.report["changed"]:
        return
    change.list_path.parent.mkdir(parents=True, exist_ok=True)
    # The list first: if the second write fails, importing the same file again completes it.
    _replace(change.list_path, change.csv_bytes)
    _replace(change.list_path.with_name(STATE_FILE_NAME), state_bytes(change.state))


def _replace(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _parse(csv_bytes: bytes | None) -> set[Team]:
    rows = csv.DictReader((csv_bytes or b"").decode("utf-8-sig").splitlines())
    return {tuple((row.get(column) or "").strip() for column in COLUMNS) for row in rows}  # type: ignore[misc]
