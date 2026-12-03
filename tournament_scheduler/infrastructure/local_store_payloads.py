"""Local aggregate I/O delegates to the canonical encoding/swap/recovery owner."""
from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from .canonical_season_layout import detect_layout, SeasonStateError
from .canonical_season_store import (
    CanonicalSeasonStore, CanonicalRevisionConflictError, CanonicalCommitDurabilityError,
    _write_season_state_atomic,
)
from .local_store_support import _season_root
from .store_errors import StoreRevisionConflictError


def _load_canonical_payloads(config: LocalStoreConfig, season: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    _season_root(config, season)
    store = CanonicalSeasonStore(config.data_root)
    if not store.has_state(season):
        return None
    try:
        snapshot = store.load(season)
        return snapshot.schedule, snapshot.decisions
    except SeasonStateError as exc:
        # Corrupt or partial state is not absence and must not be overwritten.
        raise PortError(PortErrorCode.SCHEMA_INCOMPATIBLE, str(exc)) from exc


def _write_canonical_payloads(
    config: LocalStoreConfig,
    season: str,
    schedule: Mapping[str, Any],
    decisions: Mapping[str, Any],
    *,
    export_context: Mapping[str, Any] | None = None,
    extra_evidence: Mapping[str, bytes] | None = None,
    layout: str | None = None,
    expected_revision: str | None = None,
    require_absent: bool = False,
) -> None:
    directory = _season_root(config, season)
    store = CanonicalSeasonStore(config.data_root)
    target_layout = layout or (detect_layout(directory) if store.has_state(season) else config.layout)
    try:
        _write_season_state_atomic(
            directory, dict(schedule), dict(decisions), require_absent=require_absent,
            export_context=dict(export_context) if export_context is not None else None,
            extra_evidence=extra_evidence, expected_revision=expected_revision, layout=target_layout,
        )
    except CanonicalRevisionConflictError as exc:
        raise StoreRevisionConflictError(
            expected_revision=exc.expected_revision, current_revision=exc.current_revision
        ) from exc
    except CanonicalCommitDurabilityError:
        raise
    except SeasonStateError as exc:
        raise PortError(PortErrorCode.UNAVAILABLE, str(exc)) from exc
    except ValueError as exc:
        raise PortError(PortErrorCode.SCHEMA_INCOMPATIBLE, str(exc)) from exc
    except OSError as exc:
        raise PortError(PortErrorCode.UNAVAILABLE, str(exc)) from exc
