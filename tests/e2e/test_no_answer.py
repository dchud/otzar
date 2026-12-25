"""What a page says when the server does not do what was asked."""

import pytest
from django.core.files.base import ContentFile
from playwright.sync_api import expect

from ingest.models import ScanResult
from tests.e2e.conftest import htmx_idle, login, pin_poll
from tests.photographs import jpeg_bytes

LOST = "No answer from the server. Check the connection and try again."
FAILED = "Something went wrong on the server. Try again."


def _lose(route):
    route.abort()


def _fail(route):
    route.fulfill(status=500, body="<h1>Server Error (500)</h1>")


@pytest.mark.django_db(transaction=True)
class TestNoAnswer:
    @pytest.fixture
    def details(self, page, live_server, staff_user):
        """The details read from a title page, ready to search with."""
        scan = ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output={"title": "Gesher"},
            scanned_by=staff_user,
        )
        scan.image.save("page.jpg", ContentFile(jpeg_bytes()))
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        open_it = page.get_by_role(
            "button", name="Open what was read from this photograph"
        )
        expect(open_it).to_be_visible(timeout=10000)
        pin_poll(page)
        open_it.click()
        expect(page.get_by_label("Title", exact=True)).to_have_value("Gesher")
        return page

    @pytest.mark.parametrize("happens, said", [(_lose, LOST), (_fail, FAILED)])
    def test_a_search_that_fails_says_so_and_can_be_made_again(
        self, details, happens, said
    ):
        search = details.get_by_role("button", name="Search catalogs")
        details.route("**/upload-title/", happens)
        search.click()
        alert = details.get_by_role("alert")
        expect(alert).to_contain_text(said)
        expect(alert).to_be_in_viewport()

        # What was typed is still there, and the next try clears it.
        expect(details.get_by_label("Title", exact=True)).to_have_value(
            "Gesher"
        )
        details.unroute("**/upload-title/")
        details.route(
            "**/upload-title/", lambda route: route.fulfill(body="Found it")
        )
        search.click()
        expect(details.get_by_text("Found it")).to_be_visible()
        expect(alert).to_be_hidden()

    def test_it_can_be_closed(self, details):
        details.route("**/upload-title/", _lose)
        details.get_by_role("button", name="Search catalogs").click()
        alert = details.get_by_role("alert")
        alert.get_by_role("button", name="Close").click()
        expect(alert).to_be_hidden()

    def test_a_list_that_refreshes_itself_stays_quiet(
        self, page, live_server, staff_user
    ):
        login(page, live_server)
        page.route("**/ingest/scan-title/poll/**", _lose)
        with page.expect_event(
            "requestfailed", lambda request: "poll" in request.url
        ):
            page.goto(f"{live_server.url}/ingest/scan-title/")
        # htmx lets go of the list only once it has told the page the
        # request failed, which is when the notice would be shown.
        htmx_idle(page, "title-page-results")
        expect(page.get_by_role("alert")).to_have_count(0)

    def test_on_a_phone_it_is_above_the_navigation_bar(self, details):
        details.set_viewport_size({"width": 390, "height": 844})
        details.route("**/upload-title/", _lose)
        details.get_by_role("button", name="Search catalogs").click()
        alert = details.get_by_role("alert").bounding_box()
        bar = details.get_by_role("navigation", name="Main").bounding_box()
        assert alert["y"] + alert["height"] <= bar["y"]
        assert alert["x"] >= 0
        assert alert["x"] + alert["width"] <= 390
