"""End-to-end tests for dark mode."""

import re

import pytest
from playwright.sync_api import expect

# The page's background and text colours, as relative luminance, and
# the colour scheme the browser draws form controls in.
PAGE_COLOURS = """() => {
  const channels = (colour) =>
    colour.match(/[\\d.]+/g).slice(0, 3).map(Number);
  const luminance = (colour) => {
    const [r, g, b] = channels(colour).map((v) => {
      v /= 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const body = getComputedStyle(document.body);
  return {
    background: luminance(body.backgroundColor),
    text: luminance(body.color),
    scheme: getComputedStyle(document.documentElement).colorScheme,
  };
}"""


def toggle(page):
    return page.get_by_role("button", name="Toggle dark mode")


@pytest.mark.django_db(transaction=True)
class TestDarkMode:
    def test_the_toggle_turns_the_page_dark_and_back(self, page, live_server):
        page.emulate_media(color_scheme="light")
        page.goto(live_server.url)
        light = page.evaluate(PAGE_COLOURS)
        assert light["background"] > 0.9
        assert light["text"] < 0.05

        toggle(page).click()
        expect(page.locator("html")).to_have_class(re.compile("dark"))
        dark = page.evaluate(PAGE_COLOURS)
        assert dark["background"] < 0.05
        assert dark["text"] > 0.7
        assert dark["scheme"] == "dark"

        toggle(page).click()
        expect(page.locator("html")).not_to_have_class(re.compile("dark"))
        assert page.evaluate(PAGE_COLOURS) == light

    def test_it_follows_the_system_setting_until_chosen(
        self, page, live_server
    ):
        page.emulate_media(color_scheme="dark")
        page.goto(live_server.url)
        expect(page.locator("html")).to_have_class(re.compile("dark"))

    def test_the_choice_persists_across_navigation(
        self, page, live_server, sample_record
    ):
        page.emulate_media(color_scheme="light")
        page.goto(live_server.url)
        toggle(page).click()
        expect(page.locator("html")).to_have_class(re.compile("dark"))

        page.goto(f"{live_server.url}/browse/")
        expect(page.locator("html")).to_have_class(re.compile("dark"))
        assert page.evaluate(PAGE_COLOURS)["background"] < 0.05

    def test_pages_render_in_dark_mode_without_errors(
        self, page, live_server, sample_record
    ):
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.emulate_media(color_scheme="light")
        page.goto(live_server.url)
        toggle(page).click()

        record = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        for path in ["/", "/browse/authors/", "/search/?q=social", record]:
            page.goto(f"{live_server.url}{path}")
            expect(page.locator("html")).to_have_class(re.compile("dark"))
            assert page.evaluate(PAGE_COLOURS)["background"] < 0.05

        assert errors == []
