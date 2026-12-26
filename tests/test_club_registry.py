"""Tests for the central club/calendar-source registry (clubs/registry.py)."""

import pytest

from tournament_scheduler.clubs.registry import (
    CLUB_REGISTRY,
    canonical_arena_name,
    canonicalize_club_name,
    club_for_arena,
    get_club,
    suggest_club_name,
)

ALL_NINE_CLUBS = [
    "Ringerike", "Tønsberg", "Frisk Asker", "Sandefjord Penguins",
    "Jar", "Holmen", "Skien", "Jutul", "Kongsberg",
]


class TestClubRegistry:
    """Test suite for the RVV club calendar-source registry."""

    def test_registry_covers_all_nine_rvv_clubs(self):
        assert len(CLUB_REGISTRY) == 9
        for club in ALL_NINE_CLUBS:
            assert club in CLUB_REGISTRY

    def test_get_club_returns_entry_for_each_known_name(self):
        for club in ALL_NINE_CLUBS:
            entry = get_club(club)
            assert entry.club == club
            assert entry.arena  # every entry records a home arena

    def test_get_club_normalizes_sandefjord_aliases(self):
        assert get_club("Sandefjord").club == "Sandefjord Penguins"
        assert get_club("Sandefjord Penguins Ishockeyklubb").club == "Sandefjord Penguins"

    def test_get_club_raises_helpful_error_for_unknown_club(self):
        with pytest.raises(KeyError):
            get_club("Not A Real Club")


class TestRingerikeArenaIdentity:
    """Schjongshallen is the one canonical Ringerike schedulable arena."""

    def test_canonical_capability_reports_schjongshallen(self):
        assert get_club("Ringerike").arena == "Schjongshallen"

    def test_reverse_lookup_resolves_both_names(self):
        assert club_for_arena("Schjongshallen") == "Ringerike"
        assert club_for_arena("Ringerikshallen") == "Ringerike"

    def test_canonical_arena_name_is_idempotent(self):
        # A legacy alias normalizes to the canonical name...
        assert canonical_arena_name("Ringerikshallen") == "Schjongshallen"
        # ...and the canonical name can never be rewritten back.
        assert canonical_arena_name("Schjongshallen") == "Schjongshallen"

    def test_legacy_alias_is_not_a_schedulable_arena(self):
        entry = get_club("Ringerike")
        assert "Ringerikshallen" in entry.legacy_arena_aliases
        assert entry.arena not in entry.legacy_arena_aliases

    def test_non_schedulable_venue_aliases_are_not_rewritten(self):
        # Varner Arena is a real, different venue -- it must never be silently
        # rewritten to Askerhallen by the identity normalizer.
        assert canonical_arena_name("Varner Arena") is None
        assert canonical_arena_name("Unknown Hall") is None


class TestCanonicalizeClubName:
    """Tests for the issue #272 canonical club-identity resolver."""

    def test_exact_canonical_match(self):
        for club in ALL_NINE_CLUBS:
            assert canonicalize_club_name(club) == club

    def test_known_aliases_resolve_to_canonical(self):
        assert canonicalize_club_name("Sandefjord") == "Sandefjord Penguins"
        assert canonicalize_club_name("Sandefjord Penguins Ishockeyklubb") == "Sandefjord Penguins"
        assert canonicalize_club_name("Tonsberg") == "Tønsberg"

    def test_unicode_case_and_whitespace_normalization(self):
        assert canonicalize_club_name("  SANDEFJORD PENGUINS  ") == "Sandefjord Penguins"
        assert canonicalize_club_name("sandefjord   penguins") == "Sandefjord Penguins"
        assert canonicalize_club_name("tønsberg") == "Tønsberg"
        assert canonicalize_club_name("TØNSBERG") == "Tønsberg"

    def test_unique_token_containment_match(self):
        # "Jutul" is contained as a whole token in a longer, unregistered
        # variant with no ambiguity against any other canonical club.
        assert canonicalize_club_name("IL Jutul Ishockey") == "Jutul"

    def test_ambiguous_containment_is_not_silently_collapsed(self):
        # Both "Jutul" and "Jar" could plausibly be "contained" in this
        # composite name -- must stay unresolved rather than picking either.
        result = canonicalize_club_name("Jutul/Jar Kittens")
        assert result not in ("Jutul", "Jar")
        assert result == "Jutul/Jar Kittens"

    def test_unknown_club_name_stays_unresolved(self):
        assert canonicalize_club_name("Totally Unknown FC") == "Totally Unknown FC"

    def test_suggest_club_name_is_diagnostic_only(self):
        # A close typo should surface a suggestion...
        assert suggest_club_name("Sandefjord Penguns") == "Sandefjord Penguins"
        # ...but canonicalize_club_name must never apply it automatically.
        assert canonicalize_club_name("Sandefjord Penguns") == "Sandefjord Penguns"

    def test_suggest_club_name_returns_none_for_unrelated_input(self):
        assert suggest_club_name("Totally Unrelated Name") is None

    def test_roster_loader_canonicalizes_club_names(self):
        from tournament_scheduler.intake.roster_loader import RosterLoader

        roster = RosterLoader.from_dict(
            {"Sandefjord Penguins Ishockeyklubb": {"U10": ["Sandefjord 1"]}}
        )
        assert roster.teams[0].club == "Sandefjord Penguins"

    def test_registrations_import_canonicalizes_club_names(self, tmp_path):
        from tournament_scheduler.intake.registrations import _read_registration_rows

        csv_path = tmp_path / "registrations.csv"
        csv_path.write_text(
            "SharePoint ID,Club,Team label,Age group,Status\n"
            "1,Sandefjord Penguins Ishockeyklubb,Sandefjord 1,U10,Godkjent\n",
            encoding="utf-8",
        )
        active_rows, _rejected = _read_registration_rows(csv_path)
        assert active_rows[0].club == "Sandefjord Penguins"
