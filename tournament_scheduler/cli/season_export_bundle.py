"""``rvv-miniputt season export --bundle-dir/--bundle-zip`` transport.

Composes the read-only canonical render with the offline bundle service. Local
export is never publication and never mutates canonical season state.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile

from ..application.canonical_season.store_facade import approval_report, load_decisions, load_schedule
from ..pipeline.local_bundle import build_local_bundle
from ..season.state import canonical_state_revision
from .season_export_core import render_canonical_season_export


def cmd_season_export_bundle(args: argparse.Namespace) -> int:
    def revision() -> str:
        return canonical_state_revision(
            load_schedule(args.season, root=args.root), load_decisions(args.season, root=args.root)
        )

    def requires_fresh() -> bool:
        export_state = load_decisions(args.season, root=args.root).get("export_state") or {}
        return bool(export_state.get("requires_fresh_export"))

    # Render into private staging dirs: the operator's --export-dir and the
    # pipeline work dir are not touched by a local bundle.
    with tempfile.TemporaryDirectory(prefix="rvv-bundle-render-") as scratch:
        render_args = argparse.Namespace(**vars(args))
        render_args.export_dir = f"{scratch}/export"
        render_args.work_dir = f"{scratch}/work"
        render_args.timestamped_export = False
        with contextlib.redirect_stdout(sys.stderr):
            report = build_local_bundle(
                season=args.season,
                read_canonical_revision=revision,
                export=lambda: render_canonical_season_export(render_args),
                requires_fresh_export=requires_fresh,
                approval_counts=lambda: approval_report(args.season, root=args.root)["counts"],
                output_dir=args.bundle_dir,
                zip_path=args.bundle_zip,
                locale=args.bundle_locale,
                allow_findings=frozenset(args.allow_finding or ()),
            )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0 if report["status"] == "ok" else 1
