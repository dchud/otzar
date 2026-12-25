"""Every kind of page works under the Content-Security-Policy.

The policy refuses whatever a page does not name: an inline script, a
style attribute, a script or an image from another site, a WebAssembly
module the policy does not allow. A page that needs one breaks
quietly, with nothing on the screen but an event on the page, so these
tests visit each kind of page and do what loads the rest of it -- a
search, a preview, a lookup, a photograph, the camera -- and fail on
any violation. The ``context`` fixture in conftest.py does the failing
for a test's own page; the camera has a browser of its own and is
checked here.
"""

import re
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from sources.cascade import CascadeResult
from tests.candidates import answers
from tests.e2e.conftest import (
    add_from_queue,
    choose,
    login,
    open_account_menu,
    search_results,
    watch_policy_violations,
)
from tests.e2e.test_ingest import MOCK_ISBN_RESULT
from tests.e2e.test_series_kind import TALMUD_CANDIDATE
from tests.e2e.test_title_page_handoff import (
    FIXTURE_IMAGE,
    SAMPLE_OCR_RESPONSE,
    SAMPLE_USAGE,
    WIDE_CANDIDATES,
)
from tests.phones import phone_path

WIDE = {"width": 1280, "height": 900}


def _found_on_title_search(_metadata, progress=None, again=False):
    return {"NLI": CascadeResult(records=WIDE_CANDIDATES[:2])}


@pytest.fixture
def talmud_scan(db, staff_user):
    """A scan whose record is a volume of a set."""
    ensure_fts_table()
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9781422617893",
        candidate_records=[TALMUD_CANDIDATE],
        scanned_by=staff_user,
    )


@pytest.mark.django_db(transaction=True)
class TestThePolicy:
    def test_every_page_is_sent_it_and_it_is_enforced(self, page, live_server):
        response = page.goto(live_server.url)

        assert (
            "default-src 'self'" in response.headers["content-security-policy"]
        )
        assert "content-security-policy-report-only" not in response.headers
        assert response.headers["permissions-policy"].startswith(
            "camera=(self)"
        )

    def test_an_inline_script_is_refused_and_reported(self, page, live_server):
        """What the other tests rely on: a script the policy does not
        name does not run, and the refusal reaches the test."""
        page.goto(live_server.url)

        refused = page.evaluate(
            """() => new Promise((resolve) => {
              document.addEventListener(
                "securitypolicyviolation",
                (event) => resolve(event.effectiveDirective),
                { once: true },
              );
              const script = document.createElement("script");
              script.textContent = "window.ranInline = true;";
              document.body.append(script);
            })"""
        )

        assert refused == "script-src-elem"
        assert page.evaluate("window.ranInline") is None
        page.evaluate("0")
        assert [v["directive"] for v in page.context.policy_violations] == [
            "script-src-elem"
        ]
        page.context.policy_violations.clear()


@pytest.mark.django_db(transaction=True)
class TestCatalogPages:
    def test_the_catalog_a_search_and_a_record(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(WIDE)
        login(page, live_server)
        expect(search_results(page)).to_be_visible()

        page.goto(f"{live_server.url}/search/?q=information")
        results = search_results(page)
        results.get_by_role("link", name="The social life").first.click()
        preview = page.get_by_role("complementary", name="Preview")
        preview.get_by_role("link", name="Open record").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "The social life of information"
        )
        page.get_by_role("button", name="More").click()
        expect(
            page.get_by_role("link", name="Open in the admin")
        ).to_be_visible()
        open_account_menu(page)
        expect(
            page.get_by_role("link", name="Change password")
        ).to_be_visible()

    def test_browse_lists_a_set_and_its_volumes(
        self, page, live_server, staff_user, talmud_scan
    ):
        page.set_viewport_size(WIDE)
        login(page, live_server)
        add_from_queue(page, live_server)

        page.goto(f"{live_server.url}/browse/authors/")
        page.goto(f"{live_server.url}/browse/titles/")
        preview = page.get_by_role("complementary", name="Preview")
        expect(preview.get_by_role("heading")).to_have_text("Pesahim")

        page.goto(f"{live_server.url}/browse/series/")
        preview.get_by_role("link", name="Open the set").click()
        expect(
            page.get_by_role("heading", level=1, name="Talmud Bavli")
        ).to_be_visible()

        page.get_by_role("link", name="Edit").click()
        expect(page.get_by_label("Volume specification")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestIngestPages:
    @patch("ingest.views.isbn_lookup")
    def test_an_isbn_looked_up_and_its_record_confirmed(
        self, mock_lookup, page, live_server, staff_user
    ):
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        expect(page.get_by_text("No scans to review.")).to_be_visible()

        page.get_by_label("ISBN").fill("0875847625")
        page.get_by_role("button", name="Look up").click()
        page.get_by_role("link", name="Use this record").first.click()
        choose(page, "Shelf", "Add “Floor 3” as a new", typed="Floor 3")
        page.get_by_role("button", name="Add to catalog").click()
        expect(page.get_by_role("status")).to_contain_text("Added ")

        page.goto(f"{live_server.url}/ingest/queue/")
        expect(page.get_by_role("heading", level=1)).to_be_visible()

    def test_a_record_typed_in_and_edited(self, page, live_server, staff_user):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")
        page.get_by_label("Title", exact=True).fill("A book typed in")
        choose(page, "Language", "Hebrew", typed="heb")
        page.get_by_role("button", name="Add record").click()
        page.get_by_role("status").get_by_role(
            "link", name="A book typed in"
        ).click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "A book typed in"
        )

        page.get_by_role("link", name="Edit").click()
        expect(page.get_by_role("button", name="Save changes")).to_be_visible()

    @patch("ingest.views.title_search", side_effect=_found_on_title_search)
    @patch(
        "ingest.views.extract_metadata_from_image",
        return_value=(SAMPLE_OCR_RESPONSE, SAMPLE_USAGE),
    )
    def test_a_title_page_photographed_read_and_searched(
        self, _ocr, _search, page, live_server, staff_user
    ):
        page.set_viewport_size(WIDE)
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.get_by_role("img", name="QR code")).to_be_visible()

        page.get_by_label("Take or choose a photo").set_input_files(
            FIXTURE_IMAGE
        )
        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_text("Read from the photo")).to_be_visible()

        page.get_by_role("button", name="Search catalogs").click()
        expect(
            page.get_by_role("link", name="Use this record").first
        ).to_be_visible()


@pytest.fixture
def camera_browser(playwright):
    """A browser with a fake camera, which shows a test pattern."""
    browser = playwright.chromium.launch(
        args=[
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
        ]
    )
    yield browser
    browser.close()


@pytest.mark.django_db(transaction=True)
def test_the_phone_pages_and_the_camera(
    camera_browser, live_server, staff_user
):
    """The barcode reader is WebAssembly, which the policy has to allow
    for the camera to read anything at all."""
    context = camera_browser.new_context()
    violations = watch_policy_violations(context)
    phone = context.new_page()

    phone.goto(live_server.url + phone_path(staff_user))
    phone.get_by_role("button", name="Scan with the camera").click()
    expect(
        phone.get_by_text("Hold the barcode inside the box")
    ).to_be_visible()
    phone.get_by_role("button", name="Stop scanning").click()

    phone.goto(live_server.url + phone_path(staff_user, "title"))
    expect(phone.get_by_label("Take a photo")).to_be_attached()

    phone.goto(f"{live_server.url}/ingest/phone-auth/not-a-code/")
    expect(phone.get_by_role("heading", level=1)).to_be_visible()

    phone.evaluate("0")
    assert violations == []


@pytest.mark.django_db(transaction=True)
class TestAdminAndSignInPages:
    def test_the_admin(self, page, live_server, sample_record):
        User.objects.create_superuser(
            username="admin", password="admin-pass-5512", email="a@b.example"
        )
        page.goto(f"{live_server.url}/admin/")
        page.get_by_label("Username").fill("admin")
        page.get_by_label("Password").fill("admin-pass-5512")
        page.get_by_role("button", name="Log in").click()
        expect(
            page.get_by_role("link", name="Records", exact=True)
        ).to_be_visible()

        page.goto(
            f"{live_server.url}/admin/catalog/record/"
            f"{sample_record.pk}/change/"
        )
        expect(
            page.get_by_role("button", name=re.compile("^Choose all"))
        ).to_have_count(3)

        page.goto(f"{live_server.url}/admin/catalog/spellinggroup/add/")
        expect(page.get_by_text("Already joined")).to_be_visible()

    def test_the_gate_the_login_and_the_password_change(
        self, page, live_server, staff_user, settings
    ):
        settings.SITE_PASSWORD = "open-sesame"
        page.goto(live_server.url)
        # The gate page's own style, which the policy admits by nonce.
        assert page.evaluate("getComputedStyle(document.body).display") == (
            "flex"
        )
        page.get_by_label("Site password").fill("not-it")
        page.get_by_role("button", name="Enter").click()
        expect(page.get_by_text("That password is not right.")).to_be_visible()
        page.get_by_label("Site password").fill("open-sesame")
        page.get_by_role("button", name="Enter").click()

        page.get_by_role("link", name="Log in").click()
        page.get_by_label("Username").fill("testadmin")
        page.get_by_label("Password").fill("testpass123")
        page.get_by_role("button", name="Log in").click()
        open_account_menu(page)
        page.get_by_role("link", name="Change password").click()
        expect(page.get_by_label("Old password")).to_be_visible()
