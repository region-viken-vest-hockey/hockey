"""Destination adapters package.

Each destination adapter implements the DestinationAdapter protocol
from tournament_scheduler.application.ports.destinations.
"""

from .local_destination import LocalDestination
from .github_pages_destination import GitHubPagesDestination
from .wordpress_destination import WordPressDestination
from .zip_destination import ZipDestination, create_zip_bundle

__all__ = [
    "LocalDestination",
    "GitHubPagesDestination",
    "WordPressDestination",
    "ZipDestination",
    "create_zip_bundle",
]