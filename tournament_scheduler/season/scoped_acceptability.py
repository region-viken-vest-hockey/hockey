"""Scoped authorization of newly introduced no-go placements.

Published-season maintenance asks a stricter question than initial planning. A
placement-changing operation may put a tournament on a no-go slot only when the
operator names exactly that tournament, slot and rule. There is no generic
opt-in here, and a tournament that already had a conflict is judged again when
its placement changes: the old state never authorizes the new slot.
"""

from __future__ import annotations

from typing import Any, Collection, Iterable, Mapping

from tournament_scheduler.booking.calendar_date_support import COVERED, date_support, host_calendar_source
from tournament_scheduler.season.acceptability import (
    CATEGORY_MANUAL_CALENDAR_PLACEMENT,
    CATEGORY_UNRESOLVED_PLACEMENT_OBLIGATION,
    PROFILE_CATEGORIES,
    _CATEGORY_MESSAGES,
    check_operational_acceptability,
)
from tournament_scheduler.season.placement_exceptions import (
    exact_placement,
    exception_records,
    format_specification,
    new_exception_record,
    normalize_request,
    placement_fingerprint,
    record_covers_rule,
    rule_evidence,
)

REQUIRES_SCOPED_EXCEPTION = "placement_exception"
UNUSABLE_EXCEPTION = "unusable_placement_exception"
_SLOT_FIELDS = ("date", "start_time", "host_club", "arena")


def _placed(plan: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {
        str(item.get("id")): item
        for item in plan.get("tournaments") or []
        if isinstance(item, Mapping) and item.get("id") and not item.get("cancelled")
    }


def _new_work(result: Mapping[str, Any], before_plan: Mapping[str, Any], after_plan: Mapping[str, Any]) -> dict[str, list[str]]:
    before, after = _placed(before_plan), _placed(after_plan)
    moved = {
        tournament_id
        for tournament_id, item in after.items()
        if tournament_id in before
        and any(item.get(field) != before[tournament_id].get(field) for field in _SLOT_FIELDS)
    }
    new: dict[str, list[str]] = {}
    for category in PROFILE_CATEGORIES:
        existing = set(result["before_profile"][category])
        if category != CATEGORY_UNRESOLVED_PLACEMENT_OBLIGATION:
            # The unresolved marker is planning history carried by the record,
            # not a fact about the new slot, so only a slot rule is re-judged.
            existing -= moved
        added = [item for item in result["after_profile"][category] if item not in existing]
        if added:
            new[category] = added
    return new


def _without_day_evidence(
    created: Collection[str], placed: Mapping[str, Mapping[str, Any]], problem: Mapping[str, Any] | None
) -> set[str]:
    """New tournaments on a day for which the host's calendar cannot show whether the ice is free.

    The verifier only knows whether a host has a trusted calendar. That calendar can end before the day.
    """

    return {
        tournament_id for tournament_id in created
        if (item := placed.get(tournament_id)) is not None
        and date_support(host_calendar_source(problem or {}, str(item.get("host_club") or "")), str(item.get("date")))[
            "state"] != COVERED
    }


def _mismatch(
    request: Mapping[str, Any], placement: Mapping[str, Any] | None, rules: Iterable[str], revision: str
) -> str | None:
    if request["reviewed_revision"] != revision:
        return f"was reviewed at revision {request['reviewed_revision']}, but the current revision is {revision}"
    if not rules:
        return "names a tournament that gets no new no-go placement in this operation"
    if placement is None or any(request[field] != placement[field] for field in ("minutes", *_SLOT_FIELDS)):
        return "names another placement than this operation produces"
    extra = sorted(set(request["rules"]) - set(rules))
    return f"names rules this placement does not break: {', '.join(extra)}" if extra else None


def check_scoped_acceptability(
    before_plan: Mapping[str, Any],
    before_verification: Mapping[str, Any],
    after_plan: Mapping[str, Any],
    after_verification: Mapping[str, Any],
    *,
    problem: Mapping[str, Any] | None,
    revision: str,
    supplied: Iterable[Mapping[str, Any]] = (),
    decisions: Mapping[str, Any] | None = None,
    actor: str = "",
    request_id: str = "",
    now: str = "",
    created: Collection[str] = (),
) -> dict[str, Any]:
    """Return the operational verdict where only exact placement exceptions authorize new work.

    ``supplied`` are the exceptions named by the operator in this operation.
    ``decisions`` makes already recorded exceptions applicable; automatic search
    and repair omit it. ``required_placement_exceptions`` lists every exception
    that would be needed, each with the exact text to pass back, and
    ``placement_exceptions`` the records that authorize new work; each key is
    present only when it has entries. ``created`` are the tournaments that the
    operator adds by hand; their ice must be shown by a calendar that covers the day.
    """

    result = check_operational_acceptability(before_plan, before_verification, after_plan, after_verification)
    placed = _placed(after_plan)
    profile = result["after_profile"]
    unproven = _without_day_evidence(created, placed, problem)
    profile[CATEGORY_MANUAL_CALENDAR_PLACEMENT] = sorted({*profile[CATEGORY_MANUAL_CALENDAR_PLACEMENT], *unproven})
    result["after_counts"][CATEGORY_MANUAL_CALENDAR_PLACEMENT] = len(profile[CATEGORY_MANUAL_CALENDAR_PLACEMENT])
    new = _new_work(result, before_plan, after_plan)
    requests = [normalize_request(item) for item in supplied]
    recorded = exception_records(decisions)
    unauthorized: dict[str, list[str]] = {}
    required: list[dict[str, Any]] = []
    authorized: list[dict[str, Any]] = []
    unusable: list[str] = []

    for tournament_id in sorted({item for ids in new.values() for item in ids} | {r["tournament_id"] for r in requests}):
        rules = [category for category in PROFILE_CATEGORIES if tournament_id in new.get(category, ())]
        tournament = placed.get(tournament_id)
        placement = exact_placement(tournament, problem) if tournament else None
        evidence = rule_evidence(tournament_id, placement, rules, problem, after_plan) if placement else {}
        covered: set[str] = set()
        if placement is not None:
            fingerprint = placement_fingerprint(tournament_id, placement)
            for record in recorded:
                rules_covered = {rule for rule in rules if record_covers_rule(record, fingerprint, rule, evidence[rule])}
                if rules_covered - covered:
                    authorized.append(record)
                covered |= rules_covered
        for request in (item for item in requests if item["tournament_id"] == tournament_id):
            mismatch = _mismatch(request, placement, rules, revision)
            if mismatch is not None or placement is None:
                unusable.append(f"the placement exception for {tournament_id} {mismatch or 'has no exact interval'}")
                continue
            covered |= set(request["rules"])
            authorized.append(
                new_exception_record(request, placement, evidence, actor=actor, request_id=request_id, now=now)
            )
        open_rules = [rule for rule in rules if rule not in covered]
        for rule in open_rules:
            unauthorized.setdefault(rule, []).append(tournament_id)
        if not open_rules:
            continue
        if placement is None:
            unusable.append(f"{tournament_id} has no exact interval, so no placement exception can authorize it")
        else:
            required.append(
                {
                    "tournament_id": tournament_id,
                    "placement": placement,
                    "rules": rules,
                    "evidence": evidence,
                    "exception": format_specification(tournament_id, placement, rules, revision),
                }
            )

    result["added_by_category"] = new
    result["regressions"] = [
        {
            "category": category,
            "kind": "new_operational_work",
            "tournament_ids": unauthorized[category],
            "before_count": result["before_counts"][category],
            "after_count": result["after_counts"][category],
            "requires": REQUIRES_SCOPED_EXCEPTION,
            "message": "candidate " + _CATEGORY_MESSAGES[category].format(ids=", ".join(unauthorized[category])),
        }
        for category in PROFILE_CATEGORIES
        if category in unauthorized
    ] + [
        {"category": UNUSABLE_EXCEPTION, "kind": UNUSABLE_EXCEPTION, "tournament_ids": [], "message": message}
        for message in unusable
    ]
    result["ok"] = not result["regressions"]
    if required:
        result["required_placement_exceptions"] = required
    if authorized:
        result["placement_exceptions"] = authorized
    return result


__all__ = ["REQUIRES_SCOPED_EXCEPTION", "UNUSABLE_EXCEPTION", "check_scoped_acceptability"]
