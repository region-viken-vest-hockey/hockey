"""Storage read projections: preserve uncertainty; never invent source authority.

Full source trust and freshness are evaluated by the existing application/evidence
owners. Archive presence alone cannot attest freshness or booking authority.
"""
from __future__ import annotations

from tournament_scheduler.publication.baseline import lifecycle_record, is_published_sealed
from tournament_scheduler.season.state import canonical_state_revision


def source_freshness(self, season: str) -> dict:
    present = self.has_state(season)
    result = {"season": season, "has_state": present, "backend": self.backend,
              "evidence_fresh": False, "sources_fresh": False,
              "reason": "source_freshness_unverified" if present else "no_canonical_state"}
    if present:
        snapshot = self.load(season)
        result.update(revision=canonical_state_revision(snapshot.schedule, snapshot.decisions),
                      fingerprint=snapshot.tournament_fingerprint,
                      evidence_stale=bool(snapshot.schedule.get("calendar_evidence_stale")
                                          or snapshot.decisions.get("evidence_stale")))
    return result


def approvals_state(self, season: str) -> dict:
    present = self.has_state(season)
    result = {"season": season, "has_state": present, "backend": self.backend,
              "published": False, "approved_tournaments": [], "approvals": {}}
    if not present:
        result["reason"] = "no_canonical_state"
        return result
    decisions = self.load(season).decisions
    records = decisions.get("decisions") or {}
    approvals = {tid: record for tid, record in records.items()
                 if isinstance(record, dict) and record.get("status") == "approved"}
    result.update(published=is_published_sealed(decisions), season_lifecycle=lifecycle_record(decisions),
                  approvals=approvals, approved_tournaments=sorted(approvals))
    return result
