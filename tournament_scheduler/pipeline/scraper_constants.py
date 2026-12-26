"""Shared source-type constants for Stage 2 scraping."""

from __future__ import annotations

SOURCE_OUTLOOK = "outlook"
SOURCE_HTML = "html"
SOURCE_ICAL = "ical"
SOURCE_GOOGLE = "google"
# A source whose availability is a known, deterministic fact (e.g. a club's
# fixed weekly ice-time allocation) rather than something to scrape — see
# `tournament_scheduler.booking.sandefjord_allocation` (issue #261). Never requires
# network access or credentials; Stage 2 computes its events directly.
SOURCE_FIXED_ALLOCATION = "fixed_allocation"
# A club whose ice times are entered by hand; see `pipeline.manual_ice_time_source`.
SOURCE_MANUAL_ICE_TIME = "manual_ice_time"
#: Computed locally on every run: no URL, network, credentials or cache lookup.
URL_FREE_SOURCE_TYPES = frozenset({SOURCE_FIXED_ALLOCATION, SOURCE_MANUAL_ICE_TIME})

_BROWSER_SOURCE_TYPES = {SOURCE_OUTLOOK, SOURCE_HTML}
_ICAL_SOURCE_TYPES = {SOURCE_ICAL, SOURCE_GOOGLE}
