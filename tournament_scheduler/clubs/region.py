"""The clubs and rinks of another region, read from a file the operator names.

The code carries the clubs of Region Viken Vest. ``RVV_CLUBS_FILE`` names a CSV file that
replaces all of them, so another region needs no code change. One row is one club:

- ``club`` and ``arena`` are required. An arena belongs to one club.
- ``aliases``, ``former_arenas`` and ``other_arenas`` are optional lists, separated by ``;``.
  A former name is rewritten to ``arena``. Another arena only identifies the club; tournaments
  are never planned there.
- ``latitude`` and ``longitude`` are optional, and used for travel distances.

The whole file is refused on the first problem. There is no fallback to the built-in clubs.
"""

from __future__ import annotations

import csv
import os
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CLUBS_FILE_ENV = "RVV_CLUBS_FILE"
_REQUIRED = ("club", "arena")
_LISTS = ("aliases", "former_arenas", "other_arenas")
_COORDINATES = (("latitude", 90.0), ("longitude", 180.0))
_COLUMNS = (*_REQUIRED, *_LISTS, *(name for name, _ in _COORDINATES))


class RegionClubsError(ValueError):
    """The clubs file cannot be used."""


@dataclass(frozen=True)
class RegionClub:
    club: str
    arena: str
    aliases: tuple[str, ...] = ()
    former_arenas: tuple[str, ...] = ()
    other_arenas: tuple[str, ...] = ()
    coordinates: tuple[float, float] | None = None


def _key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _coordinates(cells: dict[str, str], where: str) -> tuple[float, float] | None:
    given = [name for name, _ in _COORDINATES if cells[name]]
    if not given:
        return None
    values = []
    for name, limit in _COORDINATES:
        try:
            value = float(cells[name])
        except ValueError:
            raise RegionClubsError(f"{where}: {name} must be a number; give both coordinates or none") from None
        if not -limit <= value <= limit:
            raise RegionClubsError(f"{where}: {name} must be between {-limit:g} and {limit:g}")
        values.append(value)
    return values[0], values[1]


def _claim(owners: dict[str, str], names: tuple[str, ...], club: str, what: str, where: str) -> None:
    for name in names:
        if owners.setdefault(_key(name), club) != club:
            raise RegionClubsError(f"{where}: {what} {name!r} already belongs to {owners[_key(name)]}")


def read_region_clubs(path: Path) -> tuple[RegionClub, ...]:
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            header = [str(name or "").strip() for name in reader.fieldnames or []]
            reader.fieldnames = header
            rows = [(reader.line_num, row) for row in reader]
    except (OSError, UnicodeError, csv.Error) as exc:
        raise RegionClubsError(f"cannot read the clubs file {path}: {exc}") from exc
    missing = [name for name in _REQUIRED if name not in header]
    unknown = [name for name in header if name not in _COLUMNS]
    if missing or unknown or len(set(header)) != len(header):
        raise RegionClubsError(f"{path.name}: the columns must be {', '.join(_REQUIRED)}, and optionally "
                               f"{', '.join(_COLUMNS[len(_REQUIRED):])}, once each")
    clubs: list[RegionClub] = []
    club_names: dict[str, str] = {}
    arena_names: dict[str, str] = {}
    for line, row in rows:
        where = f"{path.name}, line {line}"
        if None in row or None in row.values():
            raise RegionClubsError(f"{where}: the row must have {len(header)} cells")
        cells = {name: str(row.get(name) or "").strip() for name in _COLUMNS}
        if not any(cells.values()):
            continue
        for name in _REQUIRED:
            if not cells[name]:
                raise RegionClubsError(f"{where}: {name} is empty")
        lists = {name: tuple(part.strip() for part in cells[name].split(";") if part.strip()) for name in _LISTS}
        club = RegionClub(cells["club"], cells["arena"], coordinates=_coordinates(cells, where), **lists)
        if _key(club.club) in club_names:
            raise RegionClubsError(f"{where}: club {club.club!r} is already in use")
        _claim(club_names, (club.club, *club.aliases), club.club, "club name", where)
        _claim(arena_names, (club.arena, *club.former_arenas, *club.other_arenas), club.club, "arena", where)
        clubs.append(club)
    if not clubs:
        raise RegionClubsError(f"{path.name}: the file has no clubs")
    return tuple(clubs)


@lru_cache(maxsize=1)
def configured_region_clubs() -> tuple[RegionClub, ...] | None:
    """The clubs from ``RVV_CLUBS_FILE``, or ``None`` when the built-in clubs apply.

    Read once: a process works with one region.
    """
    location = os.environ.get(CLUBS_FILE_ENV, "").strip()
    return read_region_clubs(Path(location)) if location else None
