"""Flags that bind ``operator publish`` to one reviewed export and its reviewed exceptions."""

from __future__ import annotations

import argparse


def add_publish_binding_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--confirm",
        dest="confirm_changes",
        default=None,
        metavar="CODE",
        help="The code printed with the table of changes. Use it with --confirm-public when no terminal is "
        "available to answer the question; it is refused if the changes are no longer the ones that were shown",
    )
    parser.add_argument(
        "--expected-revision",
        default=None,
        metavar="REVISION",
        help="Publish only if the export was built at this canonical revision; "
        "requires --expected-content-sha256 and --export-dir",
    )
    parser.add_argument(
        "--expected-content-sha256",
        default=None,
        metavar="SHA256",
        help="Publish only if the artifacts in --export-dir hash to this value, as reported by the "
        "reviewed --dry-run; requires --expected-revision and --export-dir",
    )
    parser.add_argument(
        "--expected-audit-id",
        default=None,
        metavar="AUDIT_ID",
        help="Publish only if this is the valid semantic audit of the export; requires the two flags above",
    )
    parser.add_argument(
        "--require-empty-public-delta",
        action="store_true",
        help="Presentation-only republish: refuse if any tournament or booking fact differs from "
        "the last publication, or the scope is not ELIGIBLE; requires --expected-audit-id",
    )
    parser.add_argument(
        "--accept-calendar-mismatch",
        dest="accept_calendar_mismatches",
        action="append",
        default=[],
        metavar="ID",
        help="Publish although this one tournament or calendar event contradicts the club calendars; use the id "
        "that the refusal or 'season calendar-agreement' prints; repeatable",
    )


__all__ = ["add_publish_binding_arguments"]
