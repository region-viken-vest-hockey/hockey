"""MCP Server for RVV Miniputt tournament scheduler.

Exposes the rvv-miniputt CLI as MCP tools for Claude Desktop.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

# Add the bundled tournament_scheduler to sys.path
BUNDLE_ROOT = Path(__file__).parent
sys.path.insert(0, str(BUNDLE_ROOT))

from tournament_scheduler.cli.rvv_cli import main as rvv_main
from tournament_scheduler.cli.args import build_parser


def _run_cli(command: str, args: list[str]) -> dict[str, Any]:
    """Run an rvv-miniputt CLI command and return structured output.

    Returns a dict with 'success', 'output', and optionally 'error'.
    """
    # Capture stdout/stderr
    import io
    from contextlib import redirect_stdout, redirect_stderr

    stdout_capture = io.StringIO()
    stderr_capture = io.StringIO()

    try:
        with redirect_stdout(stdout_capture), redirect_stderr(stderr_capture):
            exit_code = rvv_main([command] + args)

        stdout = stdout_capture.getvalue()
        stderr = stderr_capture.getvalue()

        return {
            "success": exit_code == 0,
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
        }
    except SystemExit as e:
        stdout = stdout_capture.getvalue()
        stderr = stderr_capture.getvalue()
        return {
            "success": e.code == 0,
            "exit_code": e.code if isinstance(e.code, int) else 1,
            "stdout": stdout,
            "stderr": stderr,
        }
    except Exception as e:
        return {
            "success": False,
            "exit_code": 1,
            "stdout": "",
            "stderr": str(e),
        }


def _run_cli_json(command: str, args: list[str]) -> dict[str, Any]:
    """Run a CLI command with --json flag and parse JSON output."""
    result = _run_cli(command, args + ["--json"])
    if result["success"] and result["stdout"].strip():
        try:
            return {"success": True, "data": json.loads(result["stdout"])}
        except json.JSONDecodeError:
            return {"success": False, "error": "Failed to parse JSON output", "raw": result["stdout"]}
    return result


def build_server() -> MCPServer:
    mcp = MCPServer("rvv-miniputt")

    # ========================================================================
    # Read-only informational commands
    # ========================================================================

    @mcp.tool(
        title="Get Version",
        description="Get the RVV Miniputt version and distribution info.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def version() -> dict[str, Any]:
        """Get version information."""
        return _run_cli_json("version", [])

    @mcp.tool(
        title="Get Capabilities",
        description="Get the machine-readable capability report (supported commands, schemas, protocol versions).",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def capabilities() -> dict[str, Any]:
        """Get capabilities report."""
        return _run_cli_json("capabilities", [])

    @mcp.tool(
        title="Get Status",
        description="Show checkpoint and log status for the pipeline.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def status() -> dict[str, Any]:
        """Show pipeline status."""
        return _run_cli("status", [])

    @mcp.tool(
        title="Get Sources Status",
        description="Show the health/status of configured calendar sources.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def sources() -> dict[str, Any]:
        """Show source health."""
        return _run_cli("sources", [])

    @mcp.tool(
        title="Get Registered Teams",
        description="List registered teams for a season.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def registered_teams(season: str | None = None) -> dict[str, Any]:
        """List registered teams."""
        args = []
        if season:
            args.extend(["--season", season])
        return _run_cli("registered-teams", args)

    @mcp.tool(
        title="Get Activities",
        description="Show activities for a season.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def activities(season: str | None = None) -> dict[str, Any]:
        """Show activities."""
        args = []
        if season:
            args.extend(["--season", season])
        return _run_cli("activities", args)

    @mcp.tool(
        title="Get Logs",
        description="Show structured pipeline run logs.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def logs(run_id: str | None = None, limit: int | None = None) -> dict[str, Any]:
        """Show pipeline logs."""
        args = []
        if run_id:
            args.extend(["--run-id", run_id])
        if limit:
            args.extend(["--limit", str(limit)])
        return _run_cli("logs", args)

    @mcp.tool(
        title="Get Tournament Info",
        description="Get information about a specific tournament.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def tournament(tournament_id: str) -> dict[str, Any]:
        """Get tournament information."""
        return _run_cli("tournament", ["--id", tournament_id])

    @mcp.tool(
        title="Get Season Info",
        description="Get information about a canonical season.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def season(season: str, command: str = "info") -> dict[str, Any]:
        """Get season information. command can be: info, preview, swap-candidates, move-candidates, participation-fairness."""
        return _run_cli("season", [season, command])

    # ========================================================================
    # Pipeline execution commands
    # ========================================================================

    @mcp.tool(
        title="Run Full Pipeline",
        description="Run the full pipeline: stages 1→4 + HTML views. Use with caution as this modifies state.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def run_pipeline(
        stage: str | None = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Run the full pipeline."""
        args = []
        if stage:
            args.extend(["--stage", stage])
        if force:
            args.append("--force")
        if dry_run:
            args.append("--dry-run")
        return _run_cli("run", args)

    @mcp.tool(
        title="Run Scrape",
        description="Scrape calendar sources. Use --refresh for full re-scrape. Note: Requires Playwright browsers to be installed.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def scrape(refresh: bool = False) -> dict[str, Any]:
        """Scrape calendars."""
        args = ["calendars"]
        if refresh:
            args.append("--refresh")
        return _run_cli("calendars", args)

    # ========================================================================
    # Operator commands (AI operator entry point)
    # ========================================================================

    @mcp.tool(
        title="Operator Run",
        description="Run the AI operator to execute a goal-oriented pipeline run.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def operator_run(goal: str, season: str | None = None) -> dict[str, Any]:
        """Run operator with a goal."""
        args = ["operator", "run", "--goal", goal]
        if season:
            args.extend(["--season", season])
        return _run_cli("operator", args)

    @mcp.tool(
        title="Operator Questions",
        description="Get questions from the operator for human input.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def operator_questions() -> dict[str, Any]:
        """Get operator questions."""
        return _run_cli("operator", ["questions"])

    @mcp.tool(
        title="Operator Answer",
        description="Provide an answer to an operator question.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def operator_answer(question_id: str, answer: str) -> dict[str, Any]:
        """Answer operator question."""
        return _run_cli("operator", ["answer", "--question-id", question_id, "--answer", answer])

    @mcp.tool(
        title="Operator Promote",
        description="Promote operator candidate to baseline.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def operator_promote(candidate_id: str) -> dict[str, Any]:
        """Promote candidate."""
        return _run_cli("operator", ["promote", "--candidate-id", candidate_id])

    @mcp.tool(
        title="Operator Health",
        description="Check operator health status.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def operator_health() -> dict[str, Any]:
        """Check operator health."""
        return _run_cli("operator", ["health"])

    # ========================================================================
    # Season mutation commands
    # ========================================================================

    @mcp.tool(
        title="Cancel Tournament",
        description="Cancel a tournament and suggest/reschedule makeup dates.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def cancel(tournament_id: str, reason: str, reschedule: bool = True) -> dict[str, Any]:
        """Cancel a tournament."""
        args = ["cancel", "--tournament-id", tournament_id, "--reason", reason]
        if not reschedule:
            args.append("--no-reschedule")
        return _run_cli("cancel", args)

    @mcp.tool(
        title="Replan Season",
        description="Replan a season with new constraints.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def replan(season: str, constraints: str | None = None) -> dict[str, Any]:
        """Replan a season."""
        args = ["replan", "--season", season]
        if constraints:
            args.extend(["--constraints", constraints])
        return _run_cli("replan", args)

    @mcp.tool(
        title="Adjust Schedule",
        description="Adjust a tournament schedule (move, swap, etc.).",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def adjust(tournament_id: str, action: str, **kwargs: Any) -> dict[str, Any]:
        """Adjust a tournament."""
        args = ["adjust", "--tournament-id", tournament_id, "--action", action]
        for key, value in kwargs.items():
            if value is not None:
                args.extend([f"--{key.replace('_', '-')}", str(value)])
        return _run_cli("adjust", args)

    # ========================================================================
    # Planning and verification commands
    # ========================================================================

    @mcp.tool(
        title="Plan Verify",
        description="Verify a Stage 3 candidate plan.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def plan_verify(candidate_path: str) -> dict[str, Any]:
        """Verify a candidate plan."""
        return _run_cli("plan", ["verify", "--candidate", candidate_path])

    @mcp.tool(
        title="Get Candidates",
        description="List available candidate plans.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def candidates(season: str | None = None) -> dict[str, Any]:
        """List candidates."""
        args = ["candidates"]
        if season:
            args.extend(["--season", season])
        return _run_cli("candidates", args)

    @mcp.tool(
        title="Critic Review",
        description="Run critic review on a candidate.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def critic(candidate_path: str) -> dict[str, Any]:
        """Run critic."""
        return _run_cli("critic", ["--candidate", candidate_path])

    @mcp.tool(
        title="Auto Adjust",
        description="Run auto-adjustment on a candidate.",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False),
    )
    def auto_adjust(candidate_path: str, apply: bool = False) -> dict[str, Any]:
        """Auto adjust."""
        args = ["auto-adjust", "--candidate", candidate_path]
        if apply:
            args.append("--apply")
        return _run_cli("auto-adjust", args)

    @mcp.tool(
        title="Verdict",
        description="Get verdict on a candidate.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def verdict(candidate_path: str) -> dict[str, Any]:
        """Get verdict."""
        return _run_cli("verdict", ["--candidate", candidate_path])

    # ========================================================================
    # Export and reporting commands
    # ========================================================================

    @mcp.tool(
        title="Export Parity",
        description="Check export parity between formats.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def export_parity(season: str) -> dict[str, Any]:
        """Check export parity."""
        return _run_cli("export-parity", ["--season", season])

    @mcp.tool(
        title="Season Export",
        description="Export a season to various formats.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def season_export(season: str, format: str = "html") -> dict[str, Any]:
        """Export season."""
        return _run_cli("season", [season, "export", "--format", format])

    # ========================================================================
    # Utility commands
    # ========================================================================

    @mcp.tool(
        title="List Commands",
        description="List all available CLI commands.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )
    def list_commands() -> dict[str, Any]:
        """List all CLI commands."""
        parser = build_parser()
        commands = []
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                commands = sorted(action.choices.keys())
                break
        return {"success": True, "commands": commands}

    return mcp


if __name__ == "__main__":
    import anyio

    async def _serve_stdio(server: MCPServer) -> None:
        await server.run_stdio_async()

    server = build_server()
    anyio.run(_serve_stdio, server)