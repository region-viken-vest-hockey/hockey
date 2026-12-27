"""Handlers for ``rvv-miniputt registrations import`` and ``registrations set-source``."""

from __future__ import annotations

import argparse
import json


def _cmd_registrations_source(args: argparse.Namespace) -> int:
    from ..intake.registration_import import apply_change, plan_import, plan_return_to_sharepoint
    from ..intake.registration_source import RegistrationSourceError

    try:
        if args.registrations_command == "import":
            change = plan_import(args.source, args.list, supplied_by=args.supplied_by, take_over=args.take_over)
        else:
            change = plan_return_to_sharepoint(args.list)
        if args.apply:
            apply_change(change, args.reviewed_token)
    except (RegistrationSourceError, OSError) as exc:
        code = getattr(exc, "code", "io_error")
        if args.json:
            print(json.dumps({"status": "refused", "code": code, "message": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"Nothing was saved [{code}]:\n{exc}")
        return 1

    report = change.report
    status = "unchanged" if not report["changed"] else "applied" if args.apply else "preview"
    if args.json:
        print(json.dumps({"status": status, **report}, ensure_ascii=False, indent=2))
        return 0
    print(f"{report['list']}: {report['teams_before']} teams now, {report['teams_after']} after.")
    for sign, key in (("+", "added"), ("-", "removed")):
        for team in report[key]:
            print(f"  {sign} {team['club']} / {team['label']} / {team['age_group']}")
    if report["source_before"] != report["source_after"]:
        print(f"Source: {report['source_before'] or 'none'} now, {report['source_after']} after.")
    if status == "unchanged":
        print("The list already matches. Nothing to save.")
    elif status == "applied":
        print("Saved. A published season is not changed by this.")
    else:
        print(f"Nothing is saved yet. To save exactly this, use --apply --reviewed-token {report['reviewed_token']}")
    return 0
