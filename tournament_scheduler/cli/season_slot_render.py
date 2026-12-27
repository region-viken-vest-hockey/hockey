"""Concise human text for a slot-candidates result; JSON stays the structured form."""

from __future__ import annotations

from typing import Any, Mapping


def render_slot_lines(result: Mapping[str, Any]) -> list[str]:
    enum = result["enumeration"]
    lines = [
        f"Slot candidates for {result['tournament_id']} ({result['season']}), revision {result['canonical_state_revision']}",
        f"  evaluated {enum['evaluated']} slots (limit {enum['limit']}); "
        + ("TRUNCATED, " + str(enum["unevaluated_count"]) + " not evaluated; " if enum["truncated"] else "")
        + "not exhaustive: weekends only, gap start/original start only, listed hosts only",
        f"  horizon {result['search_horizon']['daily_start']}-{result['search_horizon']['daily_end']} (search bound, not opening hours)",
    ]
    permissions = result["evaluation_permissions"]
    if permissions["allow_cross_half"]:
        lines.append("  exception enabled: --allow-cross-half; applying requires the same permission")
    diagnostic = result["diagnostic"]
    if not diagnostic["evaluable"]:
        lines.append("Tournament ineligible for slot evaluation: " + ", ".join(diagnostic["evaluation_blockers"]))
    for host in result["hosts"]:
        evidence = host["evidence"]
        lines.append(f"Evidence {host['host_club']} ({host['arena']}; per-host calendar): {evidence['calendar_status']}/{evidence['source_trust']}, observed {evidence['observed_at']}")
        for source in evidence["sources"]:
            age = source.get("age_hours")
            lines.append(f"    {source['name']}: age {'unknown' if age is None else f'{age:g}h'}, {source['freshness_reason']}")
        lines += [f"    warning: {message}" for message in evidence["warnings"]]
        if host["fully_occupied_days"]:
            lines.append(f"    fully occupied weekend days: {len(host['fully_occupied_days'])}")
    feasible = result["feasible_slots"]
    lines.append(f"Feasible slots ({len(feasible)}):")
    for rank, slot in enumerate(feasible, 1):
        teams = ((slot.get("consequences") or {}).get("affected_teams")) or []
        note = "requires unapprove first" if slot["requires_unapprove"] else "applicable now"
        note += "".join(f"; the start {old['start_time']} was agreed for {old['date']}" for old in slot.get("outdated_start_times") or [])
        lines.append(f"  {rank}. {slot['date']} {slot['start_time']} {slot['host_club']} / {slot['arena']}: {slot['verdict']['status']} ({note}); {len(teams)} teams affected")
    if diagnostic["evaluable"] and not feasible and result["empty_result_meaning"]:
        lines.append(f"  {result['empty_result_meaning']}")
    grouped: dict[str, list[str]] = {}
    for slot in result["rejected_slots"]:
        codes = {str(reason.get("code") or reason.get("gate")) for reason in slot["reasons"]}
        for code in codes:
            grouped.setdefault(code, []).append(slot["date"])
    lines.append(f"Rejected slots ({len(result['rejected_slots'])}) by reason:")
    for code, dates in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        unique = sorted(set(dates))
        lines.append(f"  {code}: {len(dates)} slots; dates {', '.join(unique[:4])}{' ...' if len(unique) > 4 else ''}")
    lines.append("  (use --json for every window, rule and consequence)")
    return lines
