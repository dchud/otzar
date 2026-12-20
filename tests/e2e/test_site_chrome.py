"""End-to-end tests for the repository link and build indicator."""

import pytest
from playwright.sync_api import expect

from ingest.models import ScanResult
from otzar.build_info import GITHUB_URL, BuildInfo
from otzar.context_processors import HELP_URL
from tests.candidates import named, published_by
from tests.e2e.conftest import login, open_account_menu, search_results

REPO_LINK = "otzar on GitHub, opens in a new tab"


def _overflow_offenders(page):
    """Elements whose right edge falls outside the content box.

    Not ``scrollWidth`` minus ``clientWidth``. ``clientWidth`` excludes
    a vertical scrollbar, and whether one takes layout width is a
    property of the platform rather than of the page: Windows and
    Linux draw a classic scrollbar that does, macOS, iOS and Android
    draw an overlay one that does not. That subtraction therefore
    reports which machine ran the test.

    Asking the layout instead works on every platform, and naming the
    offending element is more use than a pixel count.

    A descendant of an element that scrolls on its own -- an
    ``overflow-x: auto`` or ``scroll`` wrapper around a wide table, for
    instance -- is not page overflow. It is walked past by checking
    every ancestor, not skipped outright: the wrapper's own presence
    does not clear an *unrelated* sibling that really does escape the
    viewport.
    """
    return page.evaluate("""() => {
        const limit = document.documentElement.clientWidth;
        const hasScrollableAncestor = (el) => {
            for (let node = el.parentElement; node; node = node.parentElement) {
                const overflowX = getComputedStyle(node).overflowX;
                if (overflowX === 'auto' || overflowX === 'scroll') {
                    return true;
                }
            }
            return false;
        };
        return [...document.querySelectorAll('body *')]
            .map(el => ({el, r: el.getBoundingClientRect()}))
            .filter(({r}) => r.width > 0 && r.right > limit + 1)
            .filter(({el}) => !hasScrollableAncestor(el))
            .map(({el, r}) => `${el.tagName.toLowerCase()}`
                + `.${(el.className || '').toString().split(' ')[0]}`
                + ` right=${Math.round(r.right)} limit=${limit}`)
            .slice(0, 5);
    }""")


@pytest.mark.django_db(transaction=True)
class TestRepositoryLink:
    def test_the_footer_links_to_the_repository(self, page, live_server):
        page.goto(live_server.url)

        footer = page.get_by_role("contentinfo")
        link = footer.get_by_role("link", name=REPO_LINK)
        expect(link).to_have_attribute("href", GITHUB_URL)
        expect(link).to_have_attribute("target", "_blank")
        expect(link).to_have_attribute("rel", "noopener")

    def test_the_mark_is_inline_svg(self, page, live_server):
        page.goto(live_server.url)

        mark = page.get_by_role("link", name=REPO_LINK).locator("svg")
        expect(mark).to_have_count(1)
        assert mark.get_attribute("aria-hidden") == "true"

    def test_the_link_meets_the_touch_target_size(self, page, live_server):
        page.goto(live_server.url)

        box = page.get_by_role("link", name=REPO_LINK).bounding_box()

        assert box["height"] >= 44
        assert box["width"] >= 44

    def test_the_link_appears_on_every_page(
        self, page, live_server, sample_record
    ):
        for path in ["/", "/browse/", "/search/"]:
            page.goto(f"{live_server.url}{path}")
            expect(page.get_by_role("link", name=REPO_LINK)).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestHelp:
    NAME = "Help (opens in a new tab)"

    def test_anybody_can_open_the_guide_from_the_foot_of_a_page(
        self, page, live_server
    ):
        page.goto(live_server.url)
        link = page.get_by_role("contentinfo").get_by_role(
            "link", name=self.NAME
        )
        expect(link).to_have_attribute("href", HELP_URL)
        expect(link).to_have_attribute("target", "_blank")

    @pytest.mark.parametrize("width", [1280, 375])
    def test_the_account_menu_has_it(
        self, page, live_server, staff_user, width
    ):
        page.set_viewport_size({"width": width, "height": 800})
        login(page, live_server)
        open_account_menu(page)
        link = page.get_by_role("banner").get_by_role("link", name=self.NAME)
        expect(link).to_be_visible()
        expect(link).to_have_attribute("href", HELP_URL)


@pytest.mark.django_db(transaction=True)
class TestHeaderSearch:
    """The header carries its own search box, not just a link to
    /search/, so a query can be sent from wherever a reader lands."""

    def _search_box(self, page):
        return page.locator("header").get_by_label("Search the catalog")

    def test_search_box_is_present_on_every_page(
        self, page, live_server, sample_record
    ):
        for path in ["/", "/browse/", "/search/"]:
            page.goto(f"{live_server.url}{path}")
            expect(self._search_box(page)).to_be_visible()

    def test_search_box_meets_the_touch_target_size(self, page, live_server):
        page.goto(live_server.url)

        box = self._search_box(page).bounding_box()

        assert box["height"] >= 44

    def test_search_box_does_not_assume_left_to_right_input(
        self, page, live_server
    ):
        page.goto(live_server.url)

        expect(self._search_box(page)).to_have_attribute("dir", "auto")

    def test_submitting_from_the_home_page_header_lands_on_results(
        self, page, live_server, sample_record
    ):
        page.goto(live_server.url)

        self._search_box(page).fill("social life")
        self._search_box(page).press("Enter")

        expect(page).to_have_url(f"{live_server.url}/search/?q=social+life")
        expect(
            search_results(page).get_by_text("The social life of information")
        ).to_be_visible()

    def test_search_box_is_reachable_at_phone_width(self, page, live_server):
        """Below md the main navigation moves to the bar at the bottom
        of the screen; the search box stays in the header."""
        page.set_viewport_size({"width": 375, "height": 812})
        page.goto(live_server.url)

        expect(self._search_box(page)).to_be_visible()

        offenders = _overflow_offenders(page)
        assert not offenders, (
            "content extends past the viewport: " + "; ".join(offenders)
        )


@pytest.mark.django_db(transaction=True)
class TestBuildIndicator:
    def test_footer_links_the_commit_to_github(
        self, page, live_server, settings
    ):
        settings.BUILD_INFO = BuildInfo(
            commit="abc1234", branch="fix/leader-default", version="v0.1.0"
        )

        page.goto(live_server.url)

        commit = page.locator('footer a[href$="/commit/abc1234"]')
        expect(commit).to_have_text("abc1234")
        expect(commit).to_have_attribute("target", "_blank")
        expect(page.locator("footer")).to_contain_text(
            "branch fix/leader-default"
        )
        expect(page.locator("footer")).to_contain_text("version v0.1.0")

    def test_footer_omits_an_absent_branch_and_version(
        self, page, live_server, settings
    ):
        settings.BUILD_INFO = BuildInfo(commit="abc1234")

        page.goto(live_server.url)

        footer = page.locator("footer")
        expect(footer).to_contain_text("abc1234")
        expect(footer).not_to_contain_text("branch")
        expect(footer).not_to_contain_text("version")

    def test_footer_renders_without_git_metadata(
        self, page, live_server, settings
    ):
        """A tree with no git metadata shows a footer and no commit."""
        settings.BUILD_INFO = None
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))

        page.goto(live_server.url)

        expect(page.locator("footer")).to_contain_text("otzar")
        expect(page.locator('footer a[href*="/commit/"]')).to_have_count(0)
        expect(page.get_by_role("link", name=REPO_LINK)).to_be_visible()
        assert errors == [], f"Console errors in the footer: {errors}"


@pytest.mark.django_db(transaction=True)
class TestNothingScrollsSideways:
    """A search form must fit the narrowest phone still in use.

    A flex item defaults to ``min-width: auto``, so it will not shrink
    below its content's intrinsic width. An input's is roughly twenty
    characters, so a ``flex-1`` field stops shrinking and pushes the
    submit button out of the row instead. It is invisible at desktop
    widths and on whichever machine happens to render the button
    narrowest, which is why it survived until a Linux runner disagreed
    with a Mac about a font.

    320px is an iPhone SE, which is current hardware, not a museum
    piece.

    Signed in as staff, not anonymous: a signed-in user's header has
    the account menu's button where an anonymous visitor's has a Log in
    link, and its menu holds an Admin link only for staff, so this is
    the widest the header and its menu get.
    """

    PAGES = ("/", "/search/?q=test")

    @pytest.mark.parametrize("width", [320, 360, 375, 414])
    @pytest.mark.parametrize("path", PAGES)
    def test_content_stays_inside_the_viewport(
        self, page, live_server, width, path, staff_user
    ):
        page.set_viewport_size({"width": width, "height": 800})
        login(page, live_server)
        page.goto(f"{live_server.url}{path}")

        offenders = _overflow_offenders(page)

        assert not offenders, f"{path} at {width}px: " + "; ".join(offenders)

    @pytest.mark.parametrize("width", [320, 360, 375, 414])
    def test_review_queue_stays_inside_the_viewport(
        self, page, live_server, width, staff_user
    ):
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[
                {
                    "title": "The social life of information /",
                    "authors": [
                        named("Brown, John Seely"),
                        named("Duguid, Paul"),
                    ],
                    "publishers": [
                        published_by("Harvard Business School Press", "Boston")
                    ],
                    "place": "Boston :",
                    "date": "c2000.",
                    "isbn": "0875847625",
                    "lccn": "99049068",
                    "oclc": "42475952",
                    "series_title": "Long Enough Series Title",
                    "series_volume": "12",
                    "source_catalog": "NLI",
                }
            ],
            scanned_by=staff_user,
        )
        page.set_viewport_size({"width": width, "height": 800})
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/")

        page.get_by_text("MARC", exact=True).click()
        expect(
            page.get_by_text("The catalog sent no MARC for this record.")
        ).to_be_visible()
        offenders = _overflow_offenders(page)

        assert not offenders, f"/ingest/ at {width}px: " + "; ".join(offenders)
