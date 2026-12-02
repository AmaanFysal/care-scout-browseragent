import pytest

from carescout.browser import ActionError, Browser
from carescout.config import Settings


def find_ref(obs, name_part: str) -> int:
    return next(e["ref"] for e in obs.elements if name_part in e.get("name", ""))


def test_observe_dismisses_cookie_banner_by_rejecting(local_settings):
    with Browser(local_settings) as b:
        b.goto(local_settings.start_url)
        obs = b.observe()
        assert any("Reject additional cookies" in n for n in obs.notices)
        assert "Accept all cookies" not in obs.text
        # Only reported once.
        assert b.observe().notices == []


def test_observation_lists_elements_main_first(local_settings):
    with Browser(local_settings) as b:
        b.goto(local_settings.start_url)
        obs = b.observe()
        rendered = obs.render()
        assert "(0.3 miles away)" in rendered
        names = [e["name"] for e in obs.elements]
        # Elements inside <main> come before site navigation.
        assert names.index("Full details") < names.index("Home")
        # The hidden styled checkbox is exposed through its visible label.
        good = next(e for e in obs.elements if e["name"].startswith("Good"))
        assert good["role"] == "checkbox" and good["checked"] is False
        radius = next(e for e in obs.elements if e["role"] == "combobox")
        assert radius["value"] == "10 miles radius"


def test_click_follows_link_and_checkbox_label_toggles(local_settings):
    with Browser(local_settings) as b:
        b.goto(local_settings.start_url)
        obs = b.observe()
        b.click(find_ref(obs, "Good"))
        good = next(e for e in b.observe().elements if e["name"].startswith("Good"))
        assert good["checked"] is True
        b.click(find_ref(b.observe(), "Full details"))
        assert "Report published: 22 February 2019" in b.observe().text


def test_missing_ref_raises_action_error(local_settings):
    with Browser(local_settings) as b:
        b.goto(local_settings.start_url)
        b.observe()
        with pytest.raises(ActionError, match="not on the current page"):
            b.click(999)


def test_host_allowlist_blocks_other_sites():
    with Browser(Settings(action_delay_s=0)) as b, pytest.raises(ActionError, match="not allowed"):
        b.goto("https://evil.example.com/")


def test_cookie_preferences_saved_with_optional_cookies_off(local_settings):
    from conftest import FIXTURES

    with Browser(local_settings) as b:
        b.goto((FIXTURES / "prefs_cookies.html").as_uri())
        obs = b.observe()
        assert any("Save preferences" in n for n in obs.notices)
        assert b.page.evaluate("document.body.dataset.result") == "saved-necessary-only"
