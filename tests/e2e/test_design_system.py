"""End-to-end tests for the design system as a reader meets it.

The colour roles, the focus outline and the field sizes are described in
docs/design-system.md; these tests check what the browser draws.
"""

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import login, search_results

# Every piece of visible text whose contrast with the background behind
# it is below 4.5:1, the WCAG AA level for body text. Text under a
# reduced opacity, such as a disabled button, is exempt.
LOW_CONTRAST_TEXT = """() => {
  const parse = (colour) => {
    const parts = colour.match(/[\\d.]+/g);
    if (!parts) return null;
    const [r, g, b, a = 1] = parts.map(Number);
    return { r, g, b, a };
  };
  const luminance = ({ r, g, b }) => {
    const lin = (v) => {
      v /= 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  };
  const behind = (el) => {
    for (let e = el; e; e = e.parentElement) {
      const colour = parse(getComputedStyle(e).backgroundColor);
      if (colour && colour.a > 0) return colour;
    }
    return { r: 255, g: 255, b: 255, a: 1 };
  };
  const faded = (el) => {
    for (let e = el; e; e = e.parentElement) {
      if (Number(getComputedStyle(e).opacity) < 1) return true;
    }
    return false;
  };
  const found = [];
  for (const el of document.body.querySelectorAll("*")) {
    const ownText = [...el.childNodes].some(
      (n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim()
    );
    if (!ownText) continue;
    const box = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (box.width < 2 || box.height < 2) continue;
    if (style.visibility !== "visible" || faded(el)) continue;
    const [high, low] = [luminance(parse(style.color)), luminance(behind(el))]
      .sort((a, b) => b - a);
    const ratio = (high + 0.05) / (low + 0.05);
    if (ratio < 4.5) {
      const text = el.textContent.trim().slice(0, 40);
      found.push(`${el.tagName.toLowerCase()} "${text}" ${ratio.toFixed(2)}`);
    }
  }
  return found;
}"""

# A colour role as the browser computes it, in the mode the page is in.
ROLE = """(name) => {
  const probe = document.createElement("span");
  probe.style.color = `var(--color-${name})`;
  document.body.append(probe);
  const colour = getComputedStyle(probe).color;
  probe.remove();
  return colour;
}"""


def set_mode(page, mode):
    page.emulate_media(color_scheme=mode)
    page.add_init_script(
        f"localStorage.setItem('darkMode', '{str(mode == 'dark').lower()}')"
    )


@pytest.mark.django_db(transaction=True)
class TestReadableText:
    @pytest.mark.parametrize("mode", ["light", "dark"])
    def test_catalog_pages(self, page, live_server, sample_record, mode):
        set_mode(page, mode)
        record = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        paths = ["/", "/browse/authors/", "/search/?q=social"]
        for path in [*paths, record]:
            page.goto(f"{live_server.url}{path}")
            assert page.evaluate(LOW_CONTRAST_TEXT) == [], path

    @pytest.mark.parametrize("mode", ["light", "dark"])
    def test_ingest_pages(self, page, live_server, staff_user, mode):
        set_mode(page, mode)
        login(page, live_server)
        for path in ["/ingest/new/", "/ingest/queue/", "/ingest/scan/"]:
            page.goto(f"{live_server.url}{path}")
            assert page.evaluate(LOW_CONTRAST_TEXT) == [], path

    @pytest.mark.parametrize("mode", ["light", "dark"])
    def test_a_failed_login(self, page, live_server, staff_user, mode):
        set_mode(page, mode)
        page.goto(f"{live_server.url}/accounts/login/")
        page.get_by_label("Username").fill("testadmin")
        page.get_by_label("Password").fill("not the password")
        page.get_by_role("button", name="Log in").click()

        error = page.get_by_text("Invalid username or password.")
        expect(error).to_be_visible()
        danger = page.evaluate(ROLE, "danger")
        expect(error).to_have_css("color", danger)
        assert page.evaluate(LOW_CONTRAST_TEXT) == []


@pytest.mark.django_db(transaction=True)
class TestFocus:
    def test_the_keyboard_focus_is_outlined_in_the_accent(
        self, page, live_server
    ):
        page.goto(live_server.url)
        nav = page.get_by_role("navigation", name="Main")
        browse = nav.get_by_role("link", name="Browse", exact=True)
        for _ in range(10):
            page.keyboard.press("Tab")
            if browse.evaluate("(el) => el === document.activeElement"):
                break
        expect(browse).to_be_focused()

        accent = page.evaluate(ROLE, "accent")
        expect(browse).to_have_css("outline-style", "solid")
        expect(browse).to_have_css("outline-width", "2px")
        expect(browse).to_have_css("outline-color", accent)


@pytest.mark.django_db(transaction=True)
class TestFields:
    def test_a_field_is_16px_on_a_phone_and_14px_on_a_desk(
        self, page, live_server
    ):
        # iOS zooms into a field set smaller than 16px when it takes
        # focus, and leaves the page zoomed.
        search = page.get_by_role("searchbox", name="Search the catalog")

        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(live_server.url)
        expect(search).to_have_css("font-size", "16px")

        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(live_server.url)
        expect(search).to_have_css("font-size", "14px")

    def test_a_field_edge_and_a_button_take_their_roles(
        self, page, live_server
    ):
        page.goto(f"{live_server.url}/accounts/login/")
        username = page.get_by_label("Username")
        button = page.get_by_role("button", name="Log in")

        expect(username).to_have_css(
            "border-top-color", page.evaluate(ROLE, "control")
        )
        expect(button).to_have_css(
            "background-color", page.evaluate(ROLE, "accent")
        )
        expect(button).to_have_css("color", page.evaluate(ROLE, "on-accent"))
        assert button.bounding_box()["height"] >= 44


@pytest.mark.django_db(transaction=True)
class TestRecordLists:
    """What is under a title in a list of records -- its byline, year
    and language, another form of a heading -- is in ink, at the size
    of reading text, in both modes and at both widths."""

    @pytest.mark.parametrize("mode", ["light", "dark"])
    @pytest.mark.parametrize("width", [1280, 390], ids=["desk", "phone"])
    def test_a_row_of_results(
        self, page, live_server, sample_record, mode, width
    ):
        set_mode(page, mode)
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(f"{live_server.url}/search/?q=social")
        ink = page.evaluate(ROLE, "ink")
        row = search_results(page).get_by_role("listitem").first

        title = row.get_by_role("heading", name=sample_record.title)
        expect(title).to_have_css("font-size", "18px")
        for text in ("Brown, John Seely; Duguid, Paul", "2000", "English"):
            line = row.get_by_text(text, exact=False).last
            expect(line).to_have_css("color", ink)
            expect(line).to_have_css("font-size", "16px")

    @pytest.mark.parametrize("mode", ["light", "dark"])
    def test_another_form_of_a_heading(self, page, live_server, db, mode):
        ensure_fts_table()
        author = Author.objects.create(
            name="ביאליק, חיים נחמן", name_romanized="Bialik, Ḥayim Naḥman"
        )
        record = Record.objects.create(title="Shirim")
        record.authors.add(author)
        index_record(record)
        set_mode(page, mode)
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{live_server.url}/browse/authors/")
        ink = page.evaluate(ROLE, "ink")
        entry = (
            page.get_by_role("main").get_by_role("link", name="Bialik").first
        )
        for name in (author.name, author.name_romanized):
            form = entry.get_by_text(name, exact=True)
            expect(form).to_have_css("color", ink)
            expect(form).to_have_css("font-size", "16px")
