"""End-to-end tests for the barcode scanning page and QR handoff flow."""

import time
from unittest.mock import patch

import pytest
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from ingest.models import PhoneLink, ScanResult
from tests.candidates import answers
from tests.e2e.conftest import login, open_account_menu
from tests.e2e.test_ingest import (
    MOCK_GERMAN_ISBN_RESULT,
    MOCK_ISBN_RESULT,
)
from tests.phones import phone_path


@pytest.mark.django_db(transaction=True)
class TestBarcodeScanPage:
    """Tests for the ISBN scan page with camera scanning UI (laptop mode)."""

    def test_scan_page_has_camera_controls(
        self, page, live_server, staff_user
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        expect(page.locator("h1")).to_contain_text("Scan or enter an ISBN")
        expect(page.locator("#start-scan-btn")).to_be_visible()
        expect(page.locator("#stop-scan-btn")).to_be_hidden()
        expect(page.locator("#viewfinder")).to_be_hidden()
        expect(page.locator("#isbn-input")).to_be_visible()

    def test_scan_page_has_poll_area(self, page, live_server, staff_user):
        """The computer's page lists the scans sent from a phone."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        expect(
            page.get_by_role("heading", name="Scans to review")
        ).to_be_visible()
        expect(page.get_by_text("No scans to review")).to_be_visible()

    def test_scan_page_shows_qr_code(self, page, live_server, staff_user):
        """Laptop scan page shows QR code for phone handoff."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        qr_img = page.locator('img[alt*="QR code"]')
        expect(qr_img).to_be_visible()

    @patch("ingest.views.isbn_lookup")
    def test_laptop_lookup_shows_candidates(
        self, mock_lookup, page, live_server, staff_user
    ):
        """Direct ISBN lookup on laptop still shows candidates inline."""
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        ensure_fts_table()

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        page.fill("#isbn-input", "0875847625")
        page.click('button:text("Look up")')

        page.wait_for_selector("h3", timeout=10000)
        expect(
            page.get_by_role("heading", name="The social life of information")
        ).to_be_visible()

    @patch("ingest.views.isbn_lookup")
    def test_the_book_looked_up_is_not_listed_again_below(
        self, mock_lookup, page, live_server, staff_user
    ):
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        page.get_by_label("ISBN").fill("0875847625")
        page.get_by_role("button", name="Look up").click()
        use = page.get_by_role("link", name="Use this record")
        expect(use).to_be_visible()
        with page.expect_response("**/ingest/scan/poll/**"):
            pass
        expect(page.get_by_text("No scans to review")).to_be_visible()
        expect(use).to_have_count(1)

    @patch("ingest.views.isbn_lookup")
    def test_an_isbn_sent_twice_shows_the_scan_already_waiting(
        self, mock_lookup, page, live_server, staff_user
    ):
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        ensure_fts_table()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        header = page.get_by_role("navigation", name="Main")
        tabs = page.get_by_role("navigation", name="Ingest method")

        page.get_by_label("ISBN").fill("0875847625")
        page.get_by_role("button", name="Look up").click()
        use = page.get_by_role("link", name="Use this record")
        expect(use).to_be_visible()
        expect(tabs.get_by_role("link", name="Queue 1")).to_be_visible()

        page.get_by_role("button", name="Look up").click()

        expect(
            page.get_by_text(
                "ISBN 0875847625 is already waiting in the queue, so no "
                "second scan was made."
            )
        ).to_be_visible()
        expect(use).to_have_count(1)
        with page.expect_response("**/ingest/scan/poll/**"):
            pass
        expect(page.get_by_text("No scans to review")).to_be_visible()
        expect(tabs.get_by_role("link", name="Queue 1")).to_be_visible()
        expect(
            header.get_by_role("link", name="Queue, 1 waiting")
        ).to_be_visible()
        assert ScanResult.objects.count() == 1
        mock_lookup.assert_called_once()


@pytest.mark.django_db(transaction=True)
class TestPhoneScannerMode:
    """Tests for phone scanner mode (accessed via QR token)."""

    def test_phone_mode_shows_phone_scanner_title(
        self, page, live_server, staff_user
    ):
        """Phone auth sets phone_scanner flag, scan page shows phone UI."""
        page.goto(live_server.url + phone_path(staff_user))
        page.wait_for_url("**/ingest/scan/", timeout=5000)

        expect(page.locator("h1")).to_contain_text("Scan or enter an ISBN")
        # No QR code on phone
        expect(page.locator('img[alt*="QR code"]')).to_have_count(0)
        # No poll area on phone
        expect(page.locator("#scan-poll")).to_have_count(0)

    @patch("ingest.views.isbn_lookup")
    def test_the_phone_says_which_isbn_it_is_looking_up(
        self, mock_lookup, page, live_server, staff_user
    ):
        def slow_lookup(*args, **kwargs):
            time.sleep(1.5)
            return answers(MOCK_ISBN_RESULT)

        mock_lookup.side_effect = slow_lookup
        ensure_fts_table()

        page.goto(live_server.url + phone_path(staff_user))
        page.wait_for_url("**/ingest/scan/", timeout=5000)
        page.get_by_label("ISBN").fill("0875847625")
        page.get_by_role("button", name="Look up").click()

        expect(
            page.get_by_text("Searching for ISBN 0875847625")
        ).to_be_visible(timeout=1500)
        expect(
            page.get_by_text("Sent ISBN 0875847625 to the queue.")
        ).to_be_visible(timeout=10000)

    @patch("ingest.views.isbn_lookup")
    def test_phone_scan_sends_to_queue(
        self, mock_lookup, page, live_server, staff_user
    ):
        """Phone scan creates a ScanResult and shows confirmation."""
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        ensure_fts_table()

        page.goto(live_server.url + phone_path(staff_user))
        page.wait_for_url("**/ingest/scan/", timeout=5000)

        page.fill("#isbn-input", "0875847625")
        page.click('button:text("Look up")')

        # Phone gets confirmation, not full candidates
        page.wait_for_selector("#phone-scan-result", timeout=10000)
        expect(
            page.get_by_text("Sent ISBN 0875847625 to the queue.")
        ).to_be_visible()
        expect(page.get_by_text("1 record found.")).to_be_visible()
        expect(page.get_by_text("Ready for the next book.")).to_be_visible()

        # ScanResult was created
        scan = ScanResult.objects.get(isbn="0875847625")
        assert scan.scanned_by == staff_user
        assert scan.status == "pending"
        assert len(scan.candidate_records) == 1

    @patch("ingest.views.isbn_lookup")
    def test_laptop_poll_picks_up_phone_scan(
        self, mock_lookup, page, live_server, staff_user
    ):
        """Laptop poll endpoint returns scans created by phone."""
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        ensure_fts_table()

        # Create a scan as if the phone did it.
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[
                {**MOCK_ISBN_RESULT["NLI"][0], "source_catalog": "NLI"}
            ],
            scanned_by=staff_user,
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        # Poll should show the pending scan
        page.wait_for_selector("#scan-poll", timeout=5000)
        # Wait for the poll to fetch and render
        # Wait for the poll to render the scan with its title
        page.wait_for_selector(
            "text=The social life of information", timeout=10000
        )
        expect(
            page.locator("text=The social life of information").first
        ).to_be_visible()

    def test_a_scan_sent_later_joins_the_list_and_the_open_one_stays_open(
        self, page, live_server, staff_user
    ):
        """The list takes in each scan the phone sends without the page
        being loaded again, and leaves the one being looked at open."""
        ensure_fts_table()
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[
                {**MOCK_ISBN_RESULT["NLI"][0], "source_catalog": "NLI"}
            ],
            scanned_by=staff_user,
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        first = page.get_by_role(
            "article", name="The social life of information"
        )
        use = first.get_by_role("link", name="Use this record")
        expect(use).to_be_visible(timeout=10000)

        ScanResult.objects.create(
            scan_type="isbn",
            isbn="9783100480323",
            candidate_records=[
                {
                    **MOCK_GERMAN_ISBN_RESULT["NLI"][0],
                    "source_catalog": "NLI",
                }
            ],
            scanned_by=staff_user,
        )

        later = page.get_by_role("article", name="Der Zauberberg")
        expect(later).to_be_visible(timeout=10000)
        expect(
            later.get_by_role("link", name="Use this record")
        ).to_be_hidden()
        expect(use).to_be_visible()

        # A poll after that leaves the list as it is: nothing listed twice.
        page.wait_for_timeout(3500)
        expect(later).to_have_count(1)
        expect(use).to_be_visible()

    def test_a_scan_dealt_with_elsewhere_leaves_the_list(
        self, page, live_server, staff_user
    ):
        """A scan added or discarded on another device is taken off the
        list at the next poll, without the page being loaded again."""
        ensure_fts_table()
        scan = ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[
                {**MOCK_ISBN_RESULT["NLI"][0], "source_catalog": "NLI"}
            ],
            scanned_by=staff_user,
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        row = page.get_by_role(
            "article", name="The social life of information"
        ).first
        expect(row).to_be_visible(timeout=10000)

        scan.status = "discarded"
        scan.save()

        expect(row).to_have_count(0, timeout=10000)
        expect(page.get_by_text("No scans to review")).to_be_visible()

    def test_poll_shows_language_name(self, page, live_server, staff_user):
        """The poll names the candidate's language rather than its code."""
        ensure_fts_table()

        ScanResult.objects.create(
            scan_type="isbn",
            isbn="9783100480323",
            candidate_records=[
                {
                    **MOCK_GERMAN_ISBN_RESULT["NLI"][0],
                    "source_catalog": "NLI",
                }
            ],
            scanned_by=staff_user,
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")

        page.wait_for_selector("text=Der Zauberberg", timeout=10000)
        expect(page.get_by_text("In German.")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestQRCodeHandoff:
    """Tests for the QR code generation and phone auth endpoints."""

    def test_qr_code_generates_png(self, page, live_server, staff_user):
        """QR code endpoint returns a PNG image."""
        login(page, live_server)
        response = page.request.get(f"{live_server.url}/ingest/qr/")
        assert response.status == 200
        assert response.headers["content-type"] == "image/png"

    def test_qr_code_requires_auth(self, page, live_server, db):
        """QR code endpoint redirects to login when not authenticated."""
        response = page.request.get(
            f"{live_server.url}/ingest/qr/", max_redirects=0
        )
        assert response.status == 302

    def test_phone_auth_logs_in_and_redirects(
        self, page, live_server, staff_user
    ):
        """Phone auth endpoint validates token, logs user in, redirects to scan."""
        page.goto(live_server.url + phone_path(staff_user))
        page.wait_for_url("**/ingest/scan/", timeout=5000)
        expect(page.locator("h1")).to_contain_text("Scan or enter an ISBN")

    def test_a_code_signs_in_one_phone(
        self, page, browser, live_server, staff_user
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        expect(page.get_by_text("Signs in one phone")).to_be_visible()
        expect(page.get_by_alt_text("QR code")).to_have_js_property(
            "complete", True
        )
        link = PhoneLink.objects.latest("created_at")
        url = f"{live_server.url}/ingest/phone-auth/{link.token}/"

        phone = browser.new_context().new_page()
        phone.goto(url)
        expect(
            phone.get_by_role("heading", name="Scan or enter an ISBN")
        ).to_be_visible()
        open_account_menu(phone)
        expect(phone.get_by_text("Signed in as")).to_be_visible()
        expect(phone.get_by_role("link", name="Admin")).to_have_count(0)

        another = browser.new_context().new_page()
        another.goto(url)
        expect(
            another.get_by_role("heading", name="Scan a new code")
        ).to_be_visible()

    def test_the_code_is_drawn_again_on_coming_back_to_the_page(
        self, page, live_server, staff_user
    ):
        """A code works for a few minutes, and the page may have been in
        the background for longer."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        code = page.get_by_alt_text("QR code")
        before = code.get_attribute("src")

        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

        expect(code).not_to_have_attribute("src", before)

    def test_scan_poll_endpoint(self, page, live_server, staff_user):
        """Poll endpoint returns pending scans for the current user."""
        login(page, live_server)

        # No scans yet: no content, so the page leaves its list alone.
        response = page.request.get(f"{live_server.url}/ingest/scan/poll/")
        assert response.status == 204

        # Create a pending scan
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="1234567890",
            candidate_records=[],
            scanned_by=staff_user,
        )

        response = page.request.get(f"{live_server.url}/ingest/scan/poll/")
        assert response.status == 200
        assert "1234567890" in response.text()


@pytest.mark.django_db(transaction=True)
class TestWhenALookupGoesWrong:
    def look_up(self, page, live_server, typed):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        page.get_by_label("ISBN").fill(typed)
        page.get_by_role("button", name="Look up").click()

    @patch("ingest.views.isbn_lookup")
    def test_a_mistyped_number_is_caught_before_it_is_looked_up(
        self, mock_lookup, page, live_server, staff_user
    ):
        self.look_up(page, live_server, "978-0-8276-0942-0")
        expect(
            page.get_by_text("978-0-8276-0942-0 is not a valid ISBN")
        ).to_be_visible()
        mock_lookup.assert_not_called()

    @patch("ingest.views.isbn_lookup")
    def test_a_catalog_that_did_not_answer_is_named_and_can_be_asked_again(
        self, mock_lookup, page, live_server, staff_user
    ):
        book = MOCK_ISBN_RESULT["NLI"][0]
        mock_lookup.return_value = answers({"LC": [book]}, failed=("NLI",))
        self.look_up(page, live_server, "0-87584-762-5")

        results = page.locator("#results")
        warning = "Could not search the National Library of Israel."
        expect(results.get_by_text(warning)).to_be_visible()
        expect(
            results.get_by_role("link", name="Use this record")
        ).to_have_count(1)

        results.get_by_role("link", name="review queue").click()
        expect(page.get_by_text(warning)).to_be_visible()

        mock_lookup.return_value = answers({"NLI": [book], "LC": [book]})
        page.get_by_role("button", name="Search again").click()
        expect(page.get_by_role("link", name="Use this record")).to_have_count(
            2
        )
        expect(page.get_by_text(warning)).to_have_count(0)
        assert ScanResult.objects.get().unanswered == []
