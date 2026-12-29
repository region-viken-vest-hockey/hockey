"""The scrapers start a browser on any machine, with fixed language and time zone."""

import pytest

from tournament_scheduler.utils.chromium import launch_chromium, open_page

MISSING = "BrowserType.launch: Executable doesn't exist at /x/chrome-headless-shell"


class _Playwright:
    def __init__(self, error=None):
        self.chromium = self
        self.error = error
        self.calls = []

    def launch(self, **kwargs):
        self.calls.append(kwargs)
        if self.error and "executable_path" not in kwargs:
            raise RuntimeError(self.error)
        return "browser"


@pytest.fixture
def provided(tmp_path, monkeypatch):
    executable = tmp_path / "chromium"
    executable.write_text("")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    return str(executable)


def test_pinned_build_is_preferred(provided):
    playwright = _Playwright()
    assert launch_chromium(playwright) == "browser"
    assert playwright.calls == [{"headless": True}]


def test_missing_build_uses_the_machines_chromium(provided):
    playwright = _Playwright(MISSING)
    assert launch_chromium(playwright) == "browser"
    assert playwright.calls[-1] == {"headless": True, "executable_path": provided}


def test_missing_build_without_a_provided_chromium_still_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="Executable doesn't exist"):
        launch_chromium(_Playwright(MISSING))


def test_other_launch_failures_are_not_hidden(provided):
    playwright = _Playwright("missing system library")
    with pytest.raises(RuntimeError, match="missing system library"):
        launch_chromium(playwright)
    assert len(playwright.calls) == 1


def test_pages_never_use_the_machines_language_or_time_zone():
    class _Browser:
        def new_page(self, **options):
            return options

    assert open_page(_Browser()) == {"locale": "en-US", "timezone_id": "Europe/Oslo"}
    assert open_page(_Browser(), locale="nb-NO", viewport={"width": 1, "height": 2}) == {
        "locale": "nb-NO", "timezone_id": "Europe/Oslo", "viewport": {"width": 1, "height": 2},
    }
