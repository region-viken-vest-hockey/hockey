"""Destination adapters package.

Each destination adapter implements the DestinationAdapter protocol
from tournament_scheduler.application.ports.destinations.
"""

from .local_destination import LocalDestination
from .github_pages_destination import GitHubPagesDestination
from .wordpress_destination import WordPressDestination

__all__ = [
    "LocalDestination",
    "GitHubPagesDestination",
    "WordPressDestination",
]