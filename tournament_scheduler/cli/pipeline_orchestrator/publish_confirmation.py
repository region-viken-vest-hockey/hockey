"""Show what a publish changes, and ask the person at the terminal to confirm it."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from ...pipeline.publish_changes import CHANGES_KEY
from ..publish_changes_text import render_changes

_WORD = "publiser"


def binding_shape_refusal(args: argparse.Namespace) -> str | None:
    """Refuse a malformed binding request before anything runs (issue #682).

    The binding itself is checked by the publish action, so preview and apply
    share one validation path. This only rejects requests that cannot be bound.
    """
    expected_revision = getattr(args, "expected_revision", None)
    expected_content = getattr(args, "expected_content_sha256", None)
    empty_delta = getattr(args, "require_empty_public_delta", False)
    if empty_delta and not getattr(args, "expected_audit_id", None):
        return "--require-empty-public-delta krever --expected-audit-id."
    if empty_delta or getattr(args, "expected_audit_id", None):
        if not (expected_revision and expected_content):
            return "--expected-audit-id krever --expected-revision og --expected-content-sha256."
        if (getattr(args, "publication_scope", None) or "season") != "season":
            return "--expected-audit-id gjelder bare publisering av sesongen."
    if expected_revision is None and expected_content is None:
        return None
    if not (expected_revision and expected_content):
        return "--expected-revision og --expected-content-sha256 må oppgis sammen."
    if not getattr(args, "export_dir", None):
        return "--expected-revision krever --export-dir, slik at publiseringen er knyttet til den godkjente eksporten."
    return None


def change_table(result: Any) -> str:
    changes = result.details.get(CHANGES_KEY)
    return render_changes(changes) if changes else ""


def ask_to_confirm(args: argparse.Namespace, result: Any) -> str | None:
    """Return the code of the changes a person confirmed at the terminal, else ``None``.

    Without a terminal nobody can answer here. The caller then shows the table to the
    operator and passes the printed code back with ``--confirm``.
    """

    changes = result.details.get(CHANGES_KEY)
    if result.status != "blocked" or changes is None or getattr(args, "json", False):
        return None
    if getattr(args, "dry_run", False) or not getattr(args, "confirm_public", False):
        return None
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    print(render_changes(changes))
    try:
        answer = input(f"Skriv «{_WORD}» for å publisere disse endringene: ")
    except (EOFError, KeyboardInterrupt):
        return None
    return str(changes["code"]) if answer.strip().lower() == _WORD else None


__all__ = ["ask_to_confirm", "binding_shape_refusal", "change_table"]
