"""Hermetic, real staged-bundle stdio protocol tests (no MCP host required)."""
from __future__ import annotations

import importlib.util
import json
import os
import site
import subprocess
import sys
from pathlib import Path

import pytest

from tests.local_api_support import SEASON, TID, make_workspace as canonical_workspace
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "rvv-miniputt-mcpb"
NAMES = {"season_summary", "tournament_inspection", "ice_time_sources", "move_preview",
         "constraints", "booking_status", "move_candidates", "replacement_candidates",
         "shortage_candidates", "change_preview", "request_preview", "change_history"}


def make_workspace(tmp_path):
    workspace = canonical_workspace(tmp_path)
    (workspace / "ice_time").mkdir(exist_ok=True)
    return workspace


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("mcpb_build", SOURCE / "build_bundle.py")
    assert spec is not None and spec.loader is not None
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    destination = tmp_path_factory.mktemp("mcpb") / "bundle"
    builder.stage(destination)
    return destination


def initialize():
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "hermetic-test", "version": "1"}}}


def request(method, params=None, ident=2):
    return {"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}


def call(name, arguments=None):
    return request("tools/call", {"name": name, "arguments": arguments or {}})


def exchange(staged, workspace, messages, *, config=True, season=SEASON, redirect_after=None, before_season=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "RVV_", "GH_", "GITHUB_"))}
    if config:
        env.update(RVV_MINIPUTT_WORKSPACE=str(workspace), RVV_MINIPUTT_SEASON=season)
    # -I -S excludes cwd, PYTHONPATH, editable-install .pth files and user site.
    # Add only dependencies, then the generated bundle: never the source checkout.
    bootstrap = (
        "import sys,runpy,socket; "
        f"sys.path.extend({site.getsitepackages()!r}); "
        f"sys.path.insert(0,{str(staged / 'src')!r}); "
        f"assert {str(ROOT)!r} not in sys.path; "
        "socket.socket.connect=lambda *a,**k: (_ for _ in ()).throw(AssertionError('network denied')); "
    )
    if before_season:
        bootstrap += (
            "import datetime; from tournament_scheduler.application.canonical_season import played_lock; "
            "played_lock.current_day=lambda: datetime.date(2026,8,1); "
        )
    server = str(staged / "src" / "server.py")
    if redirect_after:
        # Swap a directory after an earlier check has succeeded, inside the real
        # staged process. Only the test hook moves paths; production code is intact.
        bootstrap += (
            f"module=runpy.run_path({server!r},run_name='test_server'); "
            f"target=module['Path']({str(workspace / 'season')!r}); "
            f"outside=module['Path']({str(workspace.parent / 'outside')!r}); "
        )
        if redirect_after == "initialize":
            bootstrap += (
                "original=module['Transport'].handle; "
                "exec('def redirect(self,request):\\n result=original(self,request)"
                "\\n if request.get(\"method\")==\"initialize\":\\n  target.rename(outside)"
                "\\n  target.symlink_to(outside, target_is_directory=True)\\n return result'); "
                "module['Transport'].handle=redirect; "
            )
        else:
            bootstrap += (
                f"original=module[{redirect_after!r}]; "
                "exec('def redirect(*args):\\n result=original(*args)\\n target.rename(outside)"
                "\\n target.symlink_to(outside, target_is_directory=True)\\n return result'); "
                f"module['main'].__globals__[{redirect_after!r}]=redirect; "
            )
        bootstrap += "raise SystemExit(module['main']())"
    else:
        bootstrap += f"runpy.run_path({server!r},run_name='__main__')"
    result = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", bootstrap],
                            cwd=workspace.parent, env=env, text=True,
                            input="".join(json.dumps(m) + "\n" for m in messages),
                            capture_output=True, timeout=60)
    return result, [json.loads(line) for line in result.stdout.splitlines()]


def payload(response):
    result = response["result"]
    assert result["content"][0]["type"] == "text"
    if result["isError"]:
        assert len(result["content"][0]["text"]) <= 300
    return result["structuredContent"]


def snapshot(workspace):
    return {str(p.relative_to(workspace)): p.read_bytes() for p in workspace.rglob("*") if p.is_file()}


def test_initialize_list_exact_schemas_and_launch_wiring(staged, tmp_path):
    workspace = make_workspace(tmp_path)
    result, responses = exchange(staged, workspace, [initialize(), request("tools/list")])
    assert result.returncode == 0, result.stderr
    assert responses[0]["result"]["protocolVersion"] == "2025-06-18"
    tools = responses[1]["result"]["tools"]
    assert {t["name"] for t in tools} == NAMES
    for tool in tools:
        assert tool["annotations"] == {"readOnlyHint": True, "destructiveHint": False,
                                       "idempotentHint": True, "openWorldHint": False}
        assert tool["inputSchema"]["additionalProperties"] is False
    move = next(t for t in tools if t["name"] == "move_preview")["inputSchema"]
    assert set(move["required"]) == {"season", "tournament_id", "request_id", "expected_revision", "dimension", "value"}
    assert set(move["properties"]["dimension"]["enum"]) == {"date", "start_time", "arena", "host_club"}
    manifest = json.loads((staged / "manifest.json").read_text())
    assert manifest["compatibility"]["platforms"] == ["linux"]
    config = manifest["server"]["mcp_config"]
    assert config["env"] == {"RVV_MINIPUTT_WORKSPACE": "${user_config.workspace}",
                              "RVV_MINIPUTT_SEASON": "${user_config.season}"}
    assert config["args"][-1] == "${__dirname}/src/server.py"
    assert {t["name"] for t in manifest["tools"]} == NAMES
    assert not list(staged.rglob("*.pyc"))
    assert not (staged / "tests").exists()
    assert not (staged / "uv.lock").exists()


def test_calls_preview_and_inspections_preserve_all_canonical_bytes(staged, tmp_path):
    workspace = make_workspace(tmp_path)
    service = CanonicalSeasonService(root=workspace / "season")
    revision = service.load(SEASON).decisions["canonical_state_revision"]
    before = snapshot(workspace)
    move = {"season": SEASON, "tournament_id": TID, "request_id": "req-mcp-0001",
            "dimension": "date", "value": "2026-09-13", "timezone": "Europe/Oslo",
            "expected_revision": revision}
    result, replies = exchange(staged, workspace, [initialize(),
        call("season_summary", {"season": SEASON}),
        call("tournament_inspection", {"season": SEASON, "tournament_id": TID}),
        call("ice_time_sources"), call("move_preview", move),
        call("move_preview", {**move, "expected_revision": "stale-revision"}),
        call("constraints", {"season": SEASON, "tournament_id": TID}), call("booking_status", {"season": SEASON}),
        call("move_candidates", {"season": SEASON, "tournament_ids": [TID]}),
        call("replacement_candidates", {"season": SEASON, "tournament_id": TID,
                                        "replace_team_label": "A1"}),
        call("move_candidates", {"season": SEASON, "tournament_ids": []}),
        call("change_preview", {"season": SEASON, "expected_revision": revision, "changes": [
            {"op": "move", "tournament_id": TID, "date": "2026-09-13"}]}),
        call("request_preview", {"season": SEASON, "type": "team_unavailable", "date_from": "2026-09-12",
                                 "teams": [{"club": "A", "label": "A1"}]}),
        call("change_history", {"season": SEASON, "tournament_id": TID}),
        call("shortage_candidates", {"season": SEASON, "age_group": "U10"}),
        call("change_preview", {"season": SEASON, "expected_revision": revision, "changes": [
            {"op": "remove_participant", "tournament_id": TID, "remove_team": "A1",
             "removal_reason": "the club asked"}]})], before_season=True)
    assert result.returncode == 0, result.stderr
    assert payload(replies[1])["result"]["revision"] == revision
    assert "result" in payload(replies[2])
    assert "result" in payload(replies[3])
    preview = payload(replies[4])["result"]
    assert preview["operation"] == "move_tournament"
    assert "verdict" in preview and "change_table" in preview
    assert payload(replies[5])["error"]["code"] == "stale_revision"
    for reply in replies[6:10]:
        assert payload(reply)["result"]["season"] == SEASON
    assert payload(replies[10])["error"]["code"] == "bad_request"
    assert payload(replies[11])["result"]["changed_tournament_ids"] == [TID]
    assert payload(replies[12])["result"]["satisfied"] is False
    assert payload(replies[13])["result"]["season"] == SEASON
    assert payload(replies[14])["result"]["shortage_count"] == 0
    assert payload(replies[15])["result"]["changed_tournament_ids"] == [TID]
    _, denied = exchange(staged, workspace, [initialize(), call("apply_move", {
        **move, "digest": preview["after_fingerprint"], "confirmed": True})])
    assert payload(denied[1])["error"]["code"] == "unsupported"
    assert snapshot(workspace) == before  # includes exact history bytes, not just revision


@pytest.mark.parametrize("name", ["run_pipeline", "operator_promote", "cancel", "replan", "apply",
                                  "apply_move", "approve", "publish", "shell", "read_file", "fetch", "unknown"])
def test_denied_tools_even_with_confirmation_digest(staged, tmp_path, name):
    workspace = make_workspace(tmp_path)
    before = snapshot(workspace)
    result, replies = exchange(staged, workspace, [initialize(), call(name, {
        "digest": "matching-reviewed-digest", "confirmed": True, "season": SEASON})])
    assert result.returncode == 0, result.stderr
    assert payload(replies[1])["error"]["code"] == "unsupported"
    assert snapshot(workspace) == before


@pytest.mark.parametrize("patch", [
    {"dimension": "cancel"}, {"value": "tomorrow"}, {"timezone": "Invalid/Zone"},
    {"expected_revision": None}, {"request_id": 4}, {"tournament_id": "../../secret"},
    {"season": "../other"}, {"digest": "matching-reviewed-digest"}, {"apply": True},
    {"value": "25:00", "dimension": "start_time"},
])
def test_malformed_intent_fails_closed(staged, tmp_path, patch):
    workspace = make_workspace(tmp_path)
    before = snapshot(workspace)
    move = {"season": SEASON, "tournament_id": TID, "request_id": "req-mcp-0001",
            "dimension": "date", "value": "2026-09-13", "timezone": "Europe/Oslo",
            "expected_revision": "unused", **patch}
    result, replies = exchange(staged, workspace, [initialize(), call("move_preview", move)])
    assert result.returncode == 0, result.stderr
    assert payload(replies[1])["error"]["code"] == "bad_request"
    assert snapshot(workspace) == before


def test_explicit_workspace_isolation_and_no_configuration_fallback(staged, tmp_path):
    populated = make_workspace(tmp_path)
    empty = tmp_path / "empty"
    (empty / "season").mkdir(parents=True)
    before = snapshot(populated)
    result, replies = exchange(staged, empty, [initialize(), call("season_summary", {"season": SEASON})])
    assert result.returncode == 2 and replies == []
    _, replies = exchange(staged, populated, [initialize(), call("season_summary", {"season": "other"})])
    assert payload(replies[1])["error"]["code"] == "unsupported"
    for workspace, season in [(Path("relative"), SEASON), (populated, "../escape")]:
        result, replies = exchange(staged, workspace, [initialize()], season=season)
        assert result.returncode == 2 and replies == []
    result, replies = exchange(staged, populated, [initialize()], config=False)
    assert result.returncode == 2 and replies == []
    assert snapshot(populated) == before


@pytest.mark.parametrize("relative", ["season", "ice_time", f"season/{SEASON}"])
def test_symlink_escape_refused_before_outside_reads_or_locks(staged, tmp_path, relative):
    workspace = make_workspace(tmp_path)
    outside = tmp_path / "outside"
    target = workspace / relative
    target.rename(outside)
    (outside / "outside-marker").write_bytes(b"must not change")
    target.symlink_to(outside, target_is_directory=True)
    before = snapshot(outside)
    entries = sorted(str(p.relative_to(outside)) for p in outside.rglob("*"))
    result, replies = exchange(staged, workspace, [initialize(),
        call("season_summary", {"season": SEASON}), call("ice_time_sources")])
    assert result.returncode == 2 and replies == []
    assert result.stderr.strip() == "RVV MCP requires an explicit valid workspace and season configuration"
    assert len(result.stderr.strip()) <= 300
    assert snapshot(outside) == before
    # Include directories as well: no new lock/temp files OR directories.
    assert sorted(str(p.relative_to(outside)) for p in outside.rglob("*")) == entries


@pytest.mark.parametrize("hook", ["load_config", "make_registry", "initialize"])
def test_redirect_after_prior_validation_is_rechecked(staged, tmp_path, hook):
    workspace = make_workspace(tmp_path)
    before = snapshot(workspace / "season")
    entries = sorted(str(p.relative_to(workspace / "season")) for p in (workspace / "season").rglob("*"))
    result, replies = exchange(staged, workspace, [initialize(),
        call("season_summary", {"season": SEASON})], redirect_after=hook)
    assert result.returncode == 0, result.stderr
    assert payload(replies[1])["error"]["code"] == "workspace_containment"
    outside = workspace.parent / "outside"
    assert snapshot(outside) == before
    assert sorted(str(p.relative_to(outside)) for p in outside.rglob("*")) == entries


def test_protocol_errors_and_notifications_cannot_execute_tools(staged, tmp_path):
    workspace = make_workspace(tmp_path)
    before = snapshot(workspace)
    result, replies = exchange(staged, workspace, [request("tools/list"), initialize(),
        {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "apply"}},
        request("apply", {"digest": "matching-reviewed-digest"}),
        call("ice_time_sources", {"path": "/etc/passwd"}),
        request("tools/call", {"name": "move_preview", "arguments": []})])
    assert result.returncode == 0, result.stderr
    assert len(replies) == 5
    assert replies[0]["error"]["code"] == -32000
    assert replies[2]["error"]["code"] == -32601
    assert payload(replies[3])["error"]["code"] == "bad_request"
    assert payload(replies[4])["error"]["code"] == "bad_request"
    assert snapshot(workspace) == before


@pytest.mark.parametrize("relative", [
    f"season/{SEASON}/schedule.json", f"season/{SEASON}/decisions.json",
    f"season/.{SEASON}.lock", f"season/{SEASON}/decisions/history.json",
    f"season/{SEASON}/decisions", "ice_time/manual.json",
])
def test_entry_symlinks_refused_with_specific_code_and_no_outside_writes(staged, tmp_path, relative):
    workspace = make_workspace(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = workspace / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    marker = outside / "marker"
    if target.exists():
        target.rename(marker)
    elif relative.endswith("/decisions"):
        marker.mkdir()
    else:
        marker.write_bytes(b"outside bytes must remain unchanged")
    target.symlink_to(marker, target_is_directory=marker.is_dir())
    before = snapshot(outside)
    entries = sorted(str(p.relative_to(outside)) for p in outside.rglob("*"))
    result, replies = exchange(staged, workspace, [initialize(),
        call("season_summary", {"season": SEASON}), call("ice_time_sources")])
    assert result.returncode == 0, result.stderr
    assert len(replies) == 3
    for reply in replies[1:]:
        assert payload(reply)["error"]["code"] == "workspace_containment"
        assert str(outside) not in reply["result"]["content"][0]["text"]
    assert snapshot(outside) == before
    assert sorted(str(p.relative_to(outside)) for p in outside.rglob("*")) == entries
