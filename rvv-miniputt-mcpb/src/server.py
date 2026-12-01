"""MCP Server for RVV Miniputt tournament scheduler.

Exposes the rvv-miniputt CLI as MCP tools for Claude Desktop.
"""

from __future__ import annotations

import argparse
import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

# Add the bundled tournament_scheduler to sys.path
BUNDLE_ROOT = Path(__file__).parent
sys.path.insert(0, str(BUNDLE_ROOT))

from tournament_scheduler.cli.rvv_cli import main as rvv_main  # noqa: E402
from tournament_scheduler.cli.args import build_parser  # noqa: E402


def _run_cli(command: str, args: list[str]) -> dict[str, Any]:
    """Run an rvv-miniputt CLI command and return structured output.

    Returns a dict with 'success', 'output', and optionally 'error'.
    """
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
            "exit_code": e.code,
            "stdout": stdout,
            "stderr": stderr,
        }
    except Exception as e:
        stdout = stdout_capture.getvalue()
        stderr = stderr_capture.getvalue()
        return {
            "success": False,
            "exit_code": -1,
            "stdout": stdout,
            "stderr": f"{stderr}\nException: {type(e).__name__}: {e}",
        }


def _build_tool_descriptions() -> list[dict[str, Any]]:
    """Build MCP tool definitions from the CLI parser."""
    parser = build_parser()
    tools = []

    # Get all subcommands
    subparsers_actions = [
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    ]

    for subparsers_action in subparsers_actions:
        for choice_name, choice_parser in subparsers_action.choices.items():
            # Skip hidden commands
            if choice_parser.description and "hidden" in choice_parser.description.lower():
                continue

            # Build parameter schema
            properties = {}
            required = []

            for action in choice_parser._actions:
                if action.dest in ("help", "command", "subcommand"):
                    continue

                param_type = "string"
                if action.type is int:
                    param_type = "integer"
                elif action.type is float:
                    param_type = "number"
                elif isinstance(action, argparse._StoreTrueAction) or isinstance(action, argparse._StoreFalseAction):
                    param_type = "boolean"

                param_desc = action.help or ""
                if action.required:
                    required.append(action.dest)

                properties[action.dest] = {
                    "type": param_type,
                    "description": param_desc,
                }

            tool = {
                "name": choice_name,
                "description": choice_parser.description or f"Run {choice_name} command",
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            }
            tools.append(tool)

    return tools


def main():
    """Run the MCP server."""
    server = MCPServer("rvv-miniputt", "2.0.0")

    # Register tools
    tools = _build_tool_descriptions()

    for tool in tools:
        @server.tool(
            name=tool["name"],
            description=tool["description"],
            input_schema=tool["inputSchema"],
            annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
        )
        async def tool_handler(arguments: dict[str, Any], tool_name=tool["name"]) -> dict[str, Any]:
            result = _run_cli(tool_name, [
                f"--{k}={v}" if not isinstance(v, bool) else (f"--{k}" if v else f"--no-{k}")
                for k, v in arguments.items()
            ])
            return result

    # Run server
    server.run()


if __name__ == "__main__":
    main()
