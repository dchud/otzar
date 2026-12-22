"""End-to-end tests for the ingest mode bar.

Cataloguing is item-by-item and the route changes with the book, so
the three ways in belong on every ingest page rather than only on
/ingest/.
"""

import pytest
from playwright.sync_api import expect

from ingest.models import ScanResult
from tests.e2e.conftest import login
from tests.phones import phone_path

INGEST_PAGES = [
    ("/ingest/scan/", "Scan or enter ISBN"),
    ("/ingest/scan-title/", "Title page"),
    ("/ingest/new/", "Enter manually"),
]


@pytest.mark.django_db(transaction=True)
class TestIngestModeNav:
    @pytest.mark.parametrize("path,label", INGEST_PAGES)
    def test_bar_is_present_and_marks_the_current_route(
        self, page, live_server, staff_user, path, label
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}{path}")

        nav = page.locator("#ingest-mode-nav")
        expect(nav).to_be_visible()
        for _, other in INGEST_PAGES:
            expect(nav.get_by_role("link", name=other)).to_be_visible()

        expect(nav.get_by_role("link", name=label)).to_have_attribute(
            "aria-current", "page"
        )

    def test_bar_navigates_between_routes(self, page, live_server, staff_user):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        page.click('#ingest-mode-nav a:text-is("Title page")')
        page.wait_for_url("**/ingest/scan-title/", timeout=5000)
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Photograph a title page"
        )

        page.click('#ingest-mode-nav a:text-is("Enter manually")')
        page.wait_for_url("**/ingest/new/", timeout=5000)
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Enter a record manually"
        )

    def test_bar_is_reachable_at_phone_width(
        self, page, live_server, staff_user
    ):
        """base.html hides its own nav here, so this bar is all there is."""
        page.set_viewport_size({"width": 375, "height": 812})
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        nav = page.locator("#ingest-mode-nav")
        expect(nav).to_be_visible()
        expect(
            nav.get_by_role("link", name="Scan or enter ISBN")
        ).to_be_visible()

        # No horizontal overflow at phone width.
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth"
            " - document.documentElement.clientWidth"
        )
        assert overflow <= 0, f"page scrolls sideways by {overflow}px"

    def test_phone_from_barcode_qr_can_switch_to_title_capture(
        self, page, live_server, staff_user
    ):
        """A phone that authenticated for barcodes must get the phone
        title-page layout when it switches, not the desktop one."""
        page.set_viewport_size({"width": 375, "height": 812})
        page.goto(live_server.url + phone_path(staff_user, "isbn"))
        page.wait_for_url("**/ingest/scan/", timeout=5000)

        page.click('#ingest-mode-nav a:text-is("Title page")')
        page.wait_for_url("**/ingest/scan-title/", timeout=5000)

        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Photograph a title page"
        )
        expect(page.get_by_text("Use your phone")).to_have_count(0)
        expect(page.get_by_label("Take a photo")).to_have_count(1)

    @pytest.mark.parametrize("path,_label", INGEST_PAGES)
    def test_no_template_comment_leaks(
        self, page, live_server, staff_user, path, _label
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}{path}")
        body = page.locator("body").inner_text()
        assert "{#" not in body
        assert "#}" not in body
        assert "{% comment %}" not in body


@pytest.mark.django_db(transaction=True)
class TestQueueCountInNav:
    """The bar's Queue item carries the count of pending scans, so a
    cataloger standing on the scan page right after scanning can tell
    whether it landed without navigating away to look."""

    def test_shows_zero_when_nothing_is_pending(
        self, page, live_server, staff_user
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        nav = page.get_by_role("navigation", name="Ingest method")
        expect(nav.get_by_role("link", name="Queue 0")).to_be_visible()

    def test_count_tracks_what_is_pending(self, page, live_server, staff_user):
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[],
            scanned_by=staff_user,
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        nav = page.get_by_role("navigation", name="Ingest method")
        expect(nav.get_by_role("link", name="Queue 1")).to_be_visible()

    def test_count_is_visible_at_phone_width(
        self, page, live_server, staff_user
    ):
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[],
            scanned_by=staff_user,
        )
        page.set_viewport_size({"width": 375, "height": 812})
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        nav = page.get_by_role("navigation", name="Ingest method")
        expect(nav.get_by_role("link", name="Queue 1")).to_be_visible()

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth"
            " - document.documentElement.clientWidth"
        )
        assert overflow <= 0, f"page scrolls sideways by {overflow}px"
