"""Bounded newline-delimited MCP stdio transport over the closed ToolRegistry.

Only initialize, ping, tools/list and tools/call are implemented. No HTTP listener,
CLI dispatch, plugin registration or model-callable apply path exists.
"""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any, BinaryIO, TextIO

from pydantic import ValidationError

# Source launch explicitly uses the installed application, not the adjacent legacy
# scaffold. Generated bundles instead contain the canonical dependency closure.
TRANSPORT_ROOT = Path(__file__).resolve().parent
if not (TRANSPORT_ROOT / ".generated-bundle").is_file():
    sys.path = [p for p in sys.path if Path(p or ".").resolve() != TRANSPORT_ROOT]

from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService  # noqa: E402
from tournament_scheduler.local_api.contracts import ApiError, OperatorIntent, SEASON_ID  # noqa: E402
from tournament_scheduler.local_api.ice_time_view import IceTimeEvidence  # noqa: E402
from tournament_scheduler.local_api.tools import ToolRegistry, ToolRefused  # noqa: E402
from tournament_scheduler.local_api.usecases import SeasonUseCases  # noqa: E402

sys.path.insert(0, str(TRANSPORT_ROOT))
from tool_inputs import DESCRIPTIONS, INPUTS, SeasonInput  # noqa: E402

PROTOCOL_VERSION = "2025-06-18"
MAX_MESSAGE = 64 * 1024
MAX_ERROR_TEXT = 300


def load_config() -> tuple[Path, str]:
    """Require explicit absolute workspace and season, never cwd/repo/install discovery."""
    raw = os.environ.get("RVV_MINIPUTT_WORKSPACE", "")
    season = os.environ.get("RVV_MINIPUTT_SEASON", "")
    if not raw or not Path(raw).is_absolute():
        raise ValueError("an explicit absolute RVV_MINIPUTT_WORKSPACE is required")
    workspace = Path(raw).resolve(strict=True)
    if not SEASON_ID.fullmatch(season):
        raise ValueError("an explicit valid RVV_MINIPUTT_SEASON is required")
    # Configuration scopes the entire session, including read tools.
    SeasonInput(season=season)
    workspace_paths(workspace, season)
    return workspace, season


def workspace_paths(workspace: Path, season: str) -> tuple[Path, Path]:
    """Fail closed before any canonical read/lock or source evidence access."""
    if not workspace.is_absolute() or not workspace.is_dir():
        raise ValueError("invalid workspace directory")
    resolved = workspace.resolve(strict=True)
    if resolved != workspace or not SEASON_ID.fullmatch(season):
        raise ValueError("workspace configuration changed")
    roots = [(workspace / "season").resolve(strict=True),
             (workspace / "season" / season).resolve(strict=True),
             (workspace / "ice_time").resolve(strict=True)]
    if any(not path.is_dir() or not path.is_relative_to(resolved) for path in roots):
        raise ValueError("workspace directories must remain inside the selected workspace")
    return roots[0], roots[2]


class WorkspaceContainment(ValueError):
    """Stable adapter refusal, independent of canonical application errors."""


def confined_tree(root: Path, workspace: Path) -> None:
    """Inspect entries without following symlinks; assumes a trusted local writer."""
    pending = [root]
    while pending:
        path = pending.pop()
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not path.resolve(strict=True).is_relative_to(workspace):
            raise WorkspaceContainment("workspace containment could not be verified")
        if stat.S_ISDIR(mode):
            pending.extend(path.iterdir())


def checked_paths(workspace: Path, season: str) -> tuple[Path, Path]:
    try:
        roots = workspace_paths(workspace, season)
        # The full season root includes .<season>.lock and partition directories.
        confined_tree(workspace / "season", workspace)
        confined_tree(workspace / "ice_time", workspace)
        return roots
    except (OSError, ValueError, RuntimeError):
        raise WorkspaceContainment("workspace containment could not be verified") from None


def make_registry(workspace: Path, season: str) -> ToolRegistry:
    # Canonical services must not be constructed before adapter containment checks.
    season_root, ice_root = checked_paths(workspace, season)
    uses = SeasonUseCases(CanonicalSeasonService(root=season_root))
    return ToolRegistry(uses, IceTimeEvidence(ice_root, required=False))


def tool_result(payload: dict, *, error: bool = False) -> dict:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if error:
        text = payload["error"]["message"][:MAX_ERROR_TEXT]
    return {"content": [{"type": "text", "text": text}],
            "structuredContent": payload, "isError": error}


def refused(code: str, message: str) -> dict:
    # Never echo caller content, filesystem paths or exception reprs in errors.
    return tool_result({"api_version": 1, "error": {"code": code, "message": message[:MAX_ERROR_TEXT]}},
                       error=True)


class Transport:
    """Session-scoped protocol adapter; only its registry can invoke application behavior."""

    def __init__(self, registry: ToolRegistry | None, season: str, workspace: Path) -> None:
        if registry is not None and set(registry.names()) != set(INPUTS):
            raise ValueError("unsupported registry surface")
        self.registry, self.season, self.workspace = registry, season, workspace
        self.initialized = False

    def call_tool(self, params: dict) -> dict:
        try:
            checked_paths(self.workspace, self.season)
            if self.registry is None:
                raise WorkspaceContainment("restart required after containment refusal")
        except WorkspaceContainment:
            return refused("workspace_containment", "workspace containment could not be verified")
        if set(params) - {"name", "arguments", "_meta"}:
            return refused("bad_request", "unsupported tools/call fields")
        name = params.get("name")
        if not isinstance(name, str) or name not in INPUTS:
            return refused("unsupported", "tool is outside the inspect/preview allowlist")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return refused("bad_request", "arguments must be an object")
        try:
            parsed = INPUTS[name].model_validate(arguments)
            values = parsed.model_dump()
            if "season" in values and values["season"] != self.season:
                return refused("unsupported", "season is outside the selected workspace session")
            if name == "move_preview":
                intent = OperatorIntent.parse({**values, "gesture": "calendar_edit"})
                result = self.registry.invoke(name, intent=intent)
            else:
                result = self.registry.invoke(name, **values)
            return tool_result({"api_version": 1, "result": result})
        except ValidationError:
            return refused("bad_request", "arguments do not match the tool input schema")
        except ToolRefused:
            return refused("unsupported", "tool is outside the inspect/preview allowlist")
        except ApiError as exc:
            # Preserve machine codes, but not unbounded domain exception text/details.
            return refused(exc.code.value, f"inspect/preview refused: {exc.code.value}")
        except Exception:
            return refused("review_required", "inspect/preview could not be verified")

    def handle(self, request: Any) -> dict | None:
        if not isinstance(request, dict):
            return self._error(None, -32600, "invalid request")
        ident = request.get("id")
        if request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return self._error(ident, -32600, "invalid request")
        method = request["method"]
        if "id" not in request:
            return None  # Notifications never execute tools.
        if not isinstance(ident, (str, int)) or isinstance(ident, bool):
            return self._error(None, -32600, "invalid request id")
        params = request.get("params", {})
        if not isinstance(params, dict):
            return self._error(ident, -32602, "params must be an object")
        if method == "initialize":
            if (self.initialized or not isinstance(params.get("protocolVersion"), str)
                    or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(params.get("clientInfo"), dict)):
                return self._error(ident, -32602, "invalid initialize")
            self.initialized = True
            result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "rvv-miniputt", "version": "2.0.0"},
                      "instructions": "Inspect and preview only; human apply is unavailable in this transport."}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return self._error(ident, -32000, "initialize is required")
        elif method == "tools/list":
            result = {"tools": [
                {"name": name, "description": DESCRIPTIONS[name],
                 "inputSchema": INPUTS[name].model_json_schema(),
                 "annotations": {"readOnlyHint": True, "destructiveHint": False,
                                 "idempotentHint": True, "openWorldHint": False}}
                for name in INPUTS]}
        elif method == "tools/call":
            result = self.call_tool(params)
        else:
            return self._error(ident, -32601, "method not supported")
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    @staticmethod
    def _error(ident: Any, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def serve(transport: Transport, source: BinaryIO, output: TextIO) -> None:
    while line := source.readline(MAX_MESSAGE + 1):
        if len(line) > MAX_MESSAGE:
            # Fail closed without buffering an arbitrarily long line.
            output.write(json.dumps(transport._error(None, -32600, "message too large")) + "\n")
            output.flush()
            return
        try:
            request = json.loads(line)
        except (ValueError, UnicodeError):
            response = transport._error(None, -32700, "invalid JSON")
        else:
            response = transport.handle(request)
        if response is not None:
            output.write(json.dumps(response, ensure_ascii=False) + "\n")
            output.flush()


def main() -> int:
    try:
        workspace, season = load_config()
        try:
            registry = make_registry(workspace, season)
        except WorkspaceContainment:
            # Keep protocol refusal observable without constructing domain services.
            registry = None
        transport = Transport(registry, season, workspace)
    except Exception:
        print("RVV MCP requires an explicit valid workspace and season configuration", file=sys.stderr)
        return 2
    # Reserve stdout for MCP framing, including when application code prints diagnostics.
    protocol_output = sys.stdout
    sys.stdout = sys.stderr
    serve(transport, sys.stdin.buffer, protocol_output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
