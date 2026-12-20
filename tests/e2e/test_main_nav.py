"""End-to-end tests for the main navigation and the account menu.

From md up the navigation sits in the header. Below md it is a bar
fixed to the bottom of the screen, and the header keeps the site name,
the search box and the account controls.
"""

import pytest
from playwright.sync_api import expect

from ingest.models import ScanResult
from tests.e2e.conftest import login, open_account_menu

DESK = {"width": 1280, "height": 900}
PHONE = {"width": 390, "height": 844}


def _header_nav(page):
    return page.get_by_role("banner").get_by_role(
        "navigation", name="Main", include_hidden=True
    )


def _phone_bar(page):
    """The navigation named Main that is not in the header: the two
    carry the same links and only one shows at any width."""
    return page.get_by_role(
        "navigation", name="Main", include_hidden=True
    ).last


def _pending(user, count):
    for _ in range(count):
        ScanResult.objects.create(
            scan_type="isbn", isbn="0875847625", scanned_by=user
        )


@pytest.mark.django_db(transaction=True)
class TestHeaderNav:
    def test_a_visitor_sees_search_and_browse_and_a_log_in_link(
        self, page, live_server
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)

        nav = _header_nav(page)
        expect(nav.get_by_role("link")).to_have_text(["Search", "Browse"])
        expect(page.get_by_role("link", name="Log in")).to_be_visible()
        expect(page.get_by_role("button", name="Account")).to_have_count(0)

    def test_a_cataloger_also_sees_add_books_and_the_queue(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size(DESK)
        login(page, live_server)

        nav = _header_nav(page)
        expect(nav.get_by_role("link")).to_have_text(
            ["Search", "Browse", "Add books", "Queue"]
        )
        nav.get_by_role("link", name="Add books").click()
        expect(page).to_have_url(f"{live_server.url}/ingest/scan/")

    def test_the_queue_link_says_how_many_scans_are_waiting(
        self, page, live_server, staff_user
    ):
        _pending(staff_user, 3)
        page.set_viewport_size(DESK)
        login(page, live_server)

        queue = _header_nav(page).get_by_role(
            "link", name="Queue, 3 waiting", exact=True
        )
        expect(queue).to_be_visible()
        expect(queue).to_contain_text("3")

    def test_an_empty_queue_shows_no_count(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size(DESK)
        login(page, live_server)

        expect(
            _header_nav(page).get_by_role("link", name="Queue", exact=True)
        ).to_be_visible()

    @pytest.mark.parametrize(
        "path,label,current",
        [
            ("/browse/authors/", "Browse", "page"),
            ("/browse/subjects/", "Browse", "true"),
            ("/search/?q=social", "Search", "page"),
            ("/ingest/scan/", "Add books", "page"),
            ("/ingest/new/", "Add books", "true"),
            ("/ingest/queue/", "Queue", "page"),
        ],
    )
    def test_the_section_of_the_page_is_marked(
        self, page, live_server, sample_record, path, label, current
    ):
        page.set_viewport_size(DESK)
        login(page, live_server)
        page.goto(f"{live_server.url}{path}")

        nav = _header_nav(page)
        marked = nav.locator("[aria-current]")
        expect(marked).to_have_count(1)
        expect(marked).to_have_text(label)
        expect(marked).to_have_attribute("aria-current", current)

    def test_a_record_page_marks_no_section(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(DESK)
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/"
            f"{sample_record.slug}/"
        )

        expect(_header_nav(page).locator("[aria-current]")).to_have_count(0)


@pytest.mark.django_db(transaction=True)
class TestPhoneBar:
    def test_the_navigation_moves_to_a_bar_at_the_bottom(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size(PHONE)
        login(page, live_server)

        expect(_header_nav(page)).to_be_hidden()
        bar = _phone_bar(page)
        expect(bar.get_by_role("link")).to_have_text(
            ["Search", "Browse", "Add", "Queue"]
        )
        box = bar.bounding_box()
        assert box["y"] + box["height"] == PHONE["height"]

    def test_a_visitor_has_search_and_browse(self, page, live_server):
        page.set_viewport_size(PHONE)
        page.goto(live_server.url)

        expect(_phone_bar(page).get_by_role("link")).to_have_text(
            ["Search", "Browse"]
        )

    def test_the_bar_marks_the_section_and_navigates(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size(PHONE)
        login(page, live_server)

        _phone_bar(page).get_by_role("link", name="Browse").click()

        expect(page).to_have_url(f"{live_server.url}/browse/authors/")
        expect(
            _phone_bar(page).get_by_role("link", name="Browse")
        ).to_have_attribute("aria-current", "page")

    def test_the_end_of_the_page_is_not_under_the_bar(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size(PHONE)
        login(page, live_server)
        page.goto(f"{live_server.url}/browse/")
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")

        footer = page.get_by_role("contentinfo").bounding_box()
        bar = _phone_bar(page).bounding_box()
        assert footer["y"] + footer["height"] <= bar["y"] + 1

    def test_from_md_the_header_carries_the_navigation(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size({"width": 768, "height": 900})
        login(page, live_server)

        expect(_header_nav(page)).to_be_visible()
        expect(_phone_bar(page)).to_be_hidden()


@pytest.mark.django_db(transaction=True)
class TestAccountMenu:
    def test_the_menu_starts_closed(self, page, live_server, staff_user):
        login(page, live_server)

        button = page.get_by_role("button", name="Account")
        expect(button).to_have_attribute("aria-expanded", "false")
        expect(page.get_by_role("button", name="Log out")).to_be_hidden()

    def test_opening_the_menu_shows_the_account_actions(
        self, page, live_server, staff_user
    ):
        login(page, live_server)

        open_account_menu(page)

        expect(page.get_by_role("button", name="Account")).to_have_attribute(
            "aria-expanded", "true"
        )
        expect(page.get_by_text("Signed in as testadmin")).to_be_visible()
        for name in ("Change password", "Admin"):
            expect(page.get_by_role("link", name=name)).to_be_visible()
        expect(page.get_by_role("button", name="Log out")).to_be_visible()

    def test_escape_closes_the_menu(self, page, live_server, staff_user):
        login(page, live_server)
        open_account_menu(page)

        page.keyboard.press("Escape")

        expect(page.get_by_role("button", name="Log out")).to_be_hidden()

    def test_a_click_elsewhere_closes_the_menu(
        self, page, live_server, staff_user
    ):
        login(page, live_server)
        open_account_menu(page)

        page.get_by_role("main").click(position={"x": 5, "y": 5})

        expect(page.get_by_role("button", name="Log out")).to_be_hidden()

    def test_the_username_shows_beside_the_button_from_lg(
        self, page, live_server, staff_user
    ):
        login(page, live_server)
        button = page.get_by_role("button", name="Account")

        page.set_viewport_size(DESK)
        expect(button.get_by_text("testadmin")).to_be_visible()

        page.set_viewport_size(PHONE)
        expect(button.get_by_text("testadmin")).to_be_hidden()
        expect(button).to_be_visible()
