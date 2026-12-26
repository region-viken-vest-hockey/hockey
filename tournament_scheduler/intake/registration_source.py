"""Which source owns the registered-team list, and whether the list still matches it.

``registered-teams.csv`` is always a complete snapshot from one source. The state file next
to it names that source and fingerprints the snapshot, so a hand edit, an older snapshot and
a list from another source are each recognised. A source keeps the list until it is changed
on purpose; ``previous_source`` records that change.

Standard library only: the integrity workflow runs this without installing dependencies.
"""

from __future__ import annotations

import csv
import hashlib
import json
from typing import Any, Mapping

SHAREPOINT = "sharepoint"
FILE = "file"
COLUMNS = ("club", "label", "age_group")
STATE_FILE_NAME = "source-state.json"

#: The field that grows with every new snapshot from a source.
_GENERATION_FIELD = {SHAREPOINT: "source_issue_number", FILE: "source_generation"}


class RegistrationSourceError(ValueError):
    """A refused team list. ``code`` is stable; the message is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def parse_state(data: bytes, *, name: str = STATE_FILE_NAME) -> dict[str, Any]:
    try:
        state = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise RegistrationSourceError("invalid_state", f"{name} is not valid JSON: {exc}") from exc
    if not isinstance(state, dict):
        raise RegistrationSourceError("invalid_state", f"{name} must be a JSON object")
    source_of(state)
    return state


def state_bytes(state: Mapping[str, Any]) -> bytes:
    return (json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def source_of(state: Mapping[str, Any]) -> tuple[str, int]:
    """Return the owning source and its generation."""
    source = state.get("source")
    if source not in _GENERATION_FIELD:
        raise RegistrationSourceError(
            "invalid_state", f"unknown registration source {source!r}; supported: {', '.join(_GENERATION_FIELD)}"
        )
    field = _GENERATION_FIELD[source]
    generation = state.get(field)
    # Zero only occurs when SharePoint is given the list before its first sync.
    lowest = 0 if source == SHAREPOINT and state.get("previous_source") else 1
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < lowest:
        raise RegistrationSourceError("invalid_state", f"{field} must be a whole number of at least {lowest}")
    if source == FILE and not str(state.get("supplied_by") or "").strip():
        raise RegistrationSourceError("invalid_state", "supplied_by must say who supplied the file")
    return source, generation


def source_ref(state: Mapping[str, Any]) -> dict[str, Any]:
    source, generation = source_of(state)
    return {"source": source, "generation": generation}


def snapshot_facts(csv_bytes: bytes) -> dict[str, Any]:
    """The part of the state that describes the list itself."""
    return {
        "schema_version": 1,
        "team_count": count_teams(csv_bytes),
        "csv_git_blob_sha": hashlib.sha1(  # noqa: S324 - Git object identity, not security
            f"blob {len(csv_bytes)}\0".encode("ascii") + csv_bytes
        ).hexdigest(),
        "csv_sha256": hashlib.sha256(csv_bytes).hexdigest(),
    }


def count_teams(csv_bytes: bytes) -> int:
    try:
        reader = csv.DictReader(csv_bytes.decode("utf-8-sig").splitlines())
    except UnicodeDecodeError as exc:
        raise RegistrationSourceError("invalid_list", f"the team list must be UTF-8: {exc}") from exc
    if tuple(reader.fieldnames or ()) != COLUMNS:
        raise RegistrationSourceError("invalid_list", f"the team list must have the columns {', '.join(COLUMNS)} in this order")
    count = 0
    for line, row in enumerate(reader, start=2):
        values = {column: (row.get(column) or "").strip() for column in COLUMNS}
        if not any(values.values()):
            continue
        missing = [column for column, value in values.items() if not value]
        if missing:
            raise RegistrationSourceError("invalid_list", f"line {line} of the team list has no {', '.join(missing)}")
        count += 1
    return count


def check_snapshot(state: Mapping[str, Any], csv_bytes: bytes) -> None:
    """Refuse a list that is not exactly what its recorded source delivered."""
    source, _generation = source_of(state)
    facts = snapshot_facts(csv_bytes)
    if any(state.get(key) != facts[key] for key in ("csv_git_blob_sha", "team_count")):
        remedy = "run a new SharePoint sync" if source == SHAREPOINT else "import the file with 'registrations import'"
        raise RegistrationSourceError(
            "unrecorded_edit",
            f"the team list has changed since it was recorded from {source}; {remedy} instead of editing the list by hand",
        )


def check_succession(
    state: Mapping[str, Any], csv_bytes: bytes, base_state: Mapping[str, Any], base_csv: bytes | None
) -> None:
    """Refuse a list that cannot follow the one already on the base branch."""
    source, generation = source_of(state)
    base_source, base_generation = source_of(base_state)
    if source != base_source:
        previous = state.get("previous_source")
        if not isinstance(previous, Mapping) or previous.get("source") != base_source:
            raise RegistrationSourceError(
                "wrong_source", f"the team list belongs to {base_source}; a list from {source} cannot replace it"
            )
        if previous.get("generation") != base_generation:
            raise RegistrationSourceError(
                "older_snapshot",
                f"the change of source was based on {base_source} snapshot {previous.get('generation')}, "
                f"but {base_generation} is current",
            )
        if source == SHAREPOINT and base_csv is not None and base_csv != csv_bytes:
            raise RegistrationSourceError(
                "unrecorded_edit", "giving the list back to SharePoint must not change it; the next sync does that"
            )
        return
    if generation < base_generation:
        raise RegistrationSourceError(
            "older_snapshot",
            f"{source} snapshot {generation} is older than {base_generation}; it could bring back removed teams",
        )
    if generation == base_generation and base_csv is not None and base_csv != csv_bytes:
        raise RegistrationSourceError("unrecorded_edit", f"the team list changed without a newer {source} snapshot")


def require_owner(state: Mapping[str, Any], source: str) -> None:
    """Stop an import from a source that does not own the list. An empty state has no owner yet."""
    if state and source_of(state)[0] != source:
        raise RegistrationSourceError(
            "wrong_source",
            f"the team list belongs to {state.get('source')}, so a list from {source} cannot replace it. "
            f"Change the source first with 'registrations set-source' or 'registrations import --take-over'",
        )


def file_state(
    csv_bytes: bytes, *, current: Mapping[str, Any], file_name: str, supplied_by: str, recorded_at: str
) -> dict[str, Any]:
    """The state after a list from a file replaces the *current* one."""
    state: dict[str, Any] = {
        **snapshot_facts(csv_bytes), "source": FILE, "source_generation": 1, "source_file": file_name,
        "supplied_by": supplied_by, "recorded_at": recorded_at,
    }
    if current:
        source, generation = source_of(current)
        if source == FILE:
            state["source_generation"] = generation + 1
            if current.get("previous_source"):
                state["previous_source"] = current["previous_source"]
        else:
            state["previous_source"] = source_ref(current)
    return state


def sharepoint_state(current: Mapping[str, Any]) -> dict[str, Any]:
    """The state after SharePoint gets the unchanged *current* list back."""
    previous = current.get("previous_source") or {}
    last_issue = previous.get("generation", 0) if previous.get("source") == SHAREPOINT else 0
    kept = {key: current[key] for key in ("schema_version", "team_count", "csv_git_blob_sha", "csv_sha256")}
    return {**kept, "source": SHAREPOINT, "source_issue_number": last_issue, "previous_source": source_ref(current)}
