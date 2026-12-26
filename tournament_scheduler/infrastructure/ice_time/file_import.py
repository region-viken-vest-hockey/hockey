"""CSV/XLSX per-rink/date/time availability import into the normalized schema."""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Mapping
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from tournament_scheduler.application.ice_time_sources.authority import Authority
from tournament_scheduler.application.ice_time_sources.validation import IceTimeValidationError
from tournament_scheduler.application.ports.common import PortError, PortErrorCode, SourceKind, SourceRef
from tournament_scheduler.application.ports.ice_time import (
    AllocationWindow,
    Completeness,
    SourceScope,
    WindowKind,
)

from tournament_scheduler.utils.worksheets import active_worksheet
from .snapshot import IceTimeSnapshot, SnapshotSource

FEATURES = frozenset({"allocations", "file", "offline"})
COLUMNS = ("venue_id", "date", "start", "end", "kind")


def _local(day: str, clock: str, tz: ZoneInfo) -> datetime:
    """Local wall time -> aware; nonexistent (DST gap) or ambiguous (fold) times are rejected."""
    naive = datetime.combine(date.fromisoformat(day), time.fromisoformat(clock))
    a = naive.replace(tzinfo=tz, fold=0)
    b = naive.replace(tzinfo=tz, fold=1)
    if a.utcoffset() != b.utcoffset():
        raise ValueError(f"ambiguous or nonexistent local time {day} {clock}")
    if a.astimezone(ZoneInfo("UTC")).astimezone(tz).replace(tzinfo=None) != naive:
        raise ValueError(f"nonexistent local time {day} {clock}")
    return a


def _rows_csv(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    return [h.strip() for h in (reader.fieldnames or [])], list(reader)


def _rows_xlsx(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    from openpyxl import load_workbook

    ws = active_worksheet(load_workbook(io.BytesIO(data), read_only=True, data_only=True))
    it = iter(ws.iter_rows(values_only=True))
    head = [str(h).strip() if h is not None else "" for h in next(it, ())]
    return head, [{h: ("" if v is None else str(v)) for h, v in zip(head, r)} for r in it
                  if any(v is not None for v in r)]


def import_snapshot(
    path: Path, *, source_id: str, timezone: str, scope: SourceScope,
    captured_at: datetime, authority: Authority | None = None,
    defaults: Mapping[str, str] | None = None,
) -> IceTimeSnapshot:
    """Parse and validate the whole file; any bad row rejects the import (no partial result).

    A ``COMPLETE`` declaration requires a typed ``Authority`` naming this file
    as its document; without one the import is PARTIAL/UNKNOWN. Imports only
    ever yield AVAILABLE/BLOCKED windows, never booking assertions. ``defaults``
    supplies the value of a column the file does not have, never of an empty cell.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise PortError(PortErrorCode.UNSUPPORTED_FEATURE, f"unsupported import format {suffix}")
    data = path.read_bytes()
    fingerprint = hashlib.sha256(data).hexdigest()
    header, rows = _rows_csv(data) if suffix == ".csv" else _rows_xlsx(data)
    missing = set(COLUMNS) - set(header)
    if not missing <= set(defaults or {}):
        raise IceTimeValidationError([f"missing columns: {sorted(missing - set(defaults or {}))}"])
    rows = [{**row, **{column: (defaults or {})[column] for column in missing}} for row in rows]
    tz = ZoneInfo(timezone)
    ref = SourceRef(source_id, SourceKind.FILE, captured_at, timezone,
                    document=path.name, fingerprint=fingerprint)
    windows: list[AllocationWindow] = []
    issues: list[str] = []
    for n, row in enumerate(rows, start=2):
        try:
            windows.append(AllocationWindow(
                ref, row["venue_id"].strip(), _local(row["date"].strip(), row["start"].strip(), tz),
                _local(row["date"].strip(), row["end"].strip(), tz), WindowKind(row["kind"].strip().lower())))
        except (ValueError, KeyError) as exc:
            issues.append(f"row {n}: {exc}")
    if issues:
        raise IceTimeValidationError(issues)
    if authority is not None:
        if authority.document != path.name:
            raise IceTimeValidationError(
                [f"authority document {authority.document!r} does not match imported file {path.name!r}"])
        if not authority.effective_from <= captured_at < authority.effective_until:
            raise IceTimeValidationError(["captured_at must fall inside the authority's effective interval"])
    completeness = Completeness.COMPLETE if authority else (
        Completeness.PARTIAL if windows else Completeness.UNKNOWN)
    return IceTimeSnapshot(ref, scope, completeness, tuple(windows),
                           fresh_until=authority.effective_until if authority else None, authority=authority)


def file_source(snapshot: IceTimeSnapshot) -> SnapshotSource:
    if snapshot.source.kind is not SourceKind.FILE:
        raise ValueError("file_source needs a file snapshot")
    return SnapshotSource(snapshot, FEATURES, snapshot.source.source_id)
