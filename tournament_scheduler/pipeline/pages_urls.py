"""Public GitHub Pages URLs derived from a Git remote URL."""

from __future__ import annotations

import re


def parse_owner_repo(remote_url: str) -> tuple[str, str] | None:
    """Extract ``(owner, repo)`` from an SSH or HTTPS GitHub remote URL."""
    remote_url = remote_url.strip()
    match = re.match(r"^git@[^:]+:([^/]+)/(.+?)(\.git)?/?$", remote_url)
    if match is None:
        match = re.match(r"^https?://[^/]+/([^/]+)/(.+?)(\.git)?/?$", remote_url)
    if match is None:
        return None
    return match.group(1), match.group(2)


def pages_urls(owner: str, repo: str, run_id: str) -> tuple[str, str]:
    base = f"https://{owner}.github.io/{repo}"
    return f"{base}/latest/", f"{base}/runs/{run_id}/"
