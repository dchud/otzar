"""End-to-end tests for the title-page phone-to-desktop handoff."""

import os
import re
import threading
import time
from contextlib import contextmanager
from typing import ClassVar
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from playwright.sync_api import expect

from catalog.models import Record
from ingest.models import APIUsageLog, ScanResult
from ingest.ocr import OCR_FIELDS
from sources import catalogs
from sources.cascade import CascadeResult
from tests.e2e.conftest import (
    TITLE_PAGE_POLL,
    Steps,
    add_from_queue,
    htmx_idle,
    login,
    pin_poll,
    poll_answered,
    unpin_poll,
)
from tests.phones import phone_path

FIXTURE_IMAGE = os.path.join(
    os.path.dirname(__file__), "..", "fixtures", "title_pages", "blank.jpg"
)

SAMPLE_OCR_RESPONSE = {
    "title": "משנה תורה",
    "subtitle": None,
    "author": "רמבם",
    "publisher": None,
    "place": "וילנא",
    "date": "1862",
    "title_romanized": "Mishneh Torah",
    "author_romanized": "Maimonides",
}

# The usage half of what a real call to extract_metadata_from_image
# returns alongside its metadata. These tests patch
# ingest.views.extract_metadata_from_image wholesale, so this stands in
# for the real function's second return value.
SAMPLE_USAGE = {
    "model": "claude-sonnet-5-6",
    "input_tokens": 1200,
    "output_tokens": 150,
}


# Candidate shapes matching what the catalogs return for a Hebrew title:
# long publisher lines, series statements, and three identifiers per row.
WIDE_CANDIDATES = [
    {
        "title": "The book of Leviticus : critical edition of the Hebrew text",
        "author": "Kanotopsky, Zvi Dov",
        "date": "1994-2003, \u00a91989-\u00a91990",
        "publisher": "W\u00fcrttembergische Bibelanstalt",
        "place": "Stuttgart",
        "series_title": "Biblia Hebraica Stuttgartensia",
        "series_volume": "2",
        "isbn": "9783438052285",
        "lccn": "75950123",
        "oclc": "891550895",
        "source_catalog": "NLI",
    },
    {
        "title": "\u05e1\u05e4\u05e8 \u05d5\u05d9\u05e7\u05e8\u05d0 = Vayikra = Leviticus",
        "author": "Scherman, Nosson",
        "date": "1994-2003, \u00a91989-\u00a91990",
        "publisher": "ArtScroll Mesorah Publications",
        "place": "Brooklyn, New York",
        "series_title": "ArtScroll series : Sapirstein edition",
        "series_volume": "3",
        "isbn": "9780899060269",
        "lccn": "2004273599",
        "oclc": "1037696818",
        "source_catalog": "NLI",
    },
]
WIDE_CANDIDATES = WIDE_CANDIDATES * 4


UPLOAD = "**/ingest/upload-title/"

# Turns away the requests the list of photos makes on its timer, and
# lets through the ones the page makes for a reason of its own: htmx
# hands a request the event that set it off, and a timer's has none.
TURN_AWAY_THE_LIST_TIMER = """() => {
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    if (
      event.detail.target.id === "title-page-results" &&
      !event.detail.requestConfig.triggeringEvent
    ) {
      event.preventDefault();
    }
  });
}"""


def send_photo(page, files=FIXTURE_IMAGE, label="Take or choose a photo"):
    """Choose *files* as the photo, and wait until the server has
    answered the upload.

    The photo is made smaller in the browser before it is sent, which
    is slow on a busy machine, so the wait is for the answer rather
    than for a time.
    """
    with page.expect_response(UPLOAD):
        page.get_by_label(label).set_input_files(files)


class OCRPosts:
    """This page's run-OCR requests and what each was answered.

    A click that sends no request, a request the server has not
    answered, and a request it refused all end in the same silence;
    telling them apart is the whole diagnosis. Put the object in the
    message of whatever assertion the silence breaks.

    Playwright hands page events to Python only while a Playwright call
    is running, and a test blocked on a ``threading.Event`` is not
    making one. Formatting the object makes a call first, so the
    message reflects what the page did up to that moment.
    """

    def __init__(self, page):
        self._page = page
        self._seen = {}
        page.on("request", self._sent)
        page.on("response", self._answered)

    def _sent(self, request):
        if request.url.endswith("/ocr/"):
            self._seen[request] = (
                f"{request.method} {request.url} -> no response yet"
            )

    def _answered(self, response):
        if response.url.endswith("/ocr/"):
            request = response.request
            self._seen[request] = (
                f"{request.method} {response.url} -> {response.status}"
            )

    def __str__(self):
        self._page.evaluate("0")
        if not self._seen:
            return "no request was sent"
        return "; ".join(self._seen.values())


class ListAnswers:
    """What this page asked for that is answered into its list of
    photos -- the list itself, and a photo's upload -- and what came
    back.

    A list that never shows a photo leaves no other trace, so put the
    object in the message of the assertion that misses it. Each entry
    says when the request was sent, counted from the first, how long
    its answer took, and how many photos the answer listed.
    """

    def __init__(self, page):
        self._page = page
        self._asked = []
        self._finished = set()
        page.on("request", self._sent)
        page.on("requestfinished", self._answered)

    def _sent(self, request):
        path = request.url.split("?")[0]
        if path.endswith(("/scan-title/poll/", "/upload-title/")):
            self._asked.append(request)

    def _answered(self, request):
        self._finished.add(request)

    def __str__(self):
        self._page.evaluate("0")
        if not self._asked:
            return "nothing was asked for"
        first = self._asked[0].timing["startTime"]
        return "; ".join(
            self._describe(request, first) for request in self._asked
        )

    def _describe(self, request, first):
        what = "the list" if request.method == "GET" else "an upload"
        sent = (request.timing["startTime"] - first) / 1000
        if request.failure:
            outcome = f"failed, {request.failure}"
        elif request not in self._finished:
            outcome = "no answer yet"
        else:
            response = request.response()
            took = request.timing["responseEnd"] / 1000
            photos = response.text().count('id="title-page-card-')
            listed = f"{photos} photo" + ("" if photos == 1 else "s")
            outcome = f"{response.status} after {took:.1f}s, {listed}"
        return f"{what} at +{sent:.1f}s: {outcome}"


def expect_a_photo_listed(page, answers, timeout=5000):
    """Wait for a photo on *page*'s list of photos. If none comes, say
    what the page asked for that is answered into the list."""
    try:
        expect(page.locator("[id^='title-page-card-']")).to_be_visible(
            timeout=timeout
        )
    except AssertionError as missing:
        raise AssertionError(
            f"{missing}\nAnswered into the list: {answers}"
        ) from None


@contextmanager
def ocr_held_open(mock_ocr):
    """Block the mocked vision call for the body of the ``with``.

    A fixed sleep gives the assertions inside a fixed budget, and on a
    loaded machine the poll they are waiting for does not reliably fit
    in it. Holding the call open instead makes the run last exactly as
    long as the assertions need: the lease stays taken while they check
    for it, and the call returns when the block ends.

    Yields the event the view sets on reaching the mock, which is after
    it has taken the lease. Waiting on that orders a second device's
    action after the lease rather than hoping for it.
    """
    reached = threading.Event()
    held = Steps()

    def blocking_ocr(_image_bytes):
        reached.set()
        held.hold()
        return SAMPLE_OCR_RESPONSE, SAMPLE_USAGE

    mock_ocr.side_effect = blocking_ocr
    try:
        yield reached
    finally:
        held.release_all()


@pytest.mark.django_db(transaction=True)
class TestTitlePageHandoff:
    def test_phone_auth_lands_on_title_capture(
        self, page, live_server, staff_user
    ):
        """Scanning a title-target QR drops the phone on the capture page."""
        page.goto(live_server.url + phone_path(staff_user, "title"))
        page.wait_for_url("**/ingest/scan-title/")

        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Photograph a title page"
        )
        # Phone view: no QR sidebar.
        expect(page.get_by_text("Use your phone")).to_have_count(0)
        # The phone's button takes a photo; it does not offer to choose one.
        expect(page.get_by_label("Take a photo")).to_have_attribute(
            "capture", "environment"
        )
        # Guard against multi-line {# ... #} comment leaks: Django's
        # short-comment syntax is single-line only and silently leaks
        # multi-line comments as visible text.
        body = page.locator("body").inner_text()
        assert "{#" not in body
        assert "#}" not in body

    def test_desktop_view_has_no_template_comment_leaks(
        self, page, live_server, staff_user
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        body = page.locator("body").inner_text()
        assert "{#" not in body
        assert "#}" not in body

    def test_desktop_view_shows_qr_sidebar(
        self, page, live_server, staff_user
    ):
        """Desktop view renders the QR handoff sidebar with target=title."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Photograph a title page"
        )
        qr_img = page.locator('img[alt*="QR code"]')
        expect(qr_img).to_be_visible()
        src = qr_img.get_attribute("src")
        assert "target=title" in (src or "")

    def test_phone_upload_appears_in_desktop_poll(
        self, browser, live_server, staff_user
    ):
        """Two contexts: phone uploads a photo; desktop poll picks it up."""
        # Desktop context — logged in via session form.
        desktop = browser.new_context()
        desktop_page = desktop.new_page()
        desktop_lists = ListAnswers(desktop_page)
        login(desktop_page, live_server)
        desktop_page.goto(f"{live_server.url}/ingest/scan-title/")

        # Initial poll shows empty state.
        expect(desktop_page.get_by_text("No photos to review")).to_be_visible()

        # Phone context — authenticates via QR token.
        phone = browser.new_context()
        phone_page = phone.new_page()
        phone_lists = ListAnswers(phone_page)
        phone_page.goto(live_server.url + phone_path(staff_user, "title"))
        phone_page.wait_for_url("**/ingest/scan-title/")

        # Phone takes the photo, which is sent as soon as it is chosen.
        send_photo(phone_page, label="Take a photo")

        # Phone view shows the card.
        expect_a_photo_listed(phone_page, phone_lists)

        # Desktop poll picks it up within the next cycle.
        expect_a_photo_listed(desktop_page, desktop_lists, timeout=10000)
        expect(
            desktop_page.get_by_role("button", name="Read this photograph")
        ).to_be_visible()
        expect(
            desktop_page.get_by_role("button", name="Discard this photograph")
        ).to_be_visible()

        # The card must actually display the uploaded image, not a broken
        # img tag. Fetch the src and verify it 200s.
        card_img = desktop_page.get_by_role(
            "img", name="The photograph, full size (opens in a new tab)"
        )
        expect(card_img).to_be_visible()
        img_src = card_img.get_attribute("src")
        assert img_src and img_src.startswith("/media/"), (
            f"image src looks wrong: {img_src!r}"
        )
        img_response = desktop_page.request.get(f"{live_server.url}{img_src}")
        assert img_response.status == 200, (
            f"image url {img_src} returned {img_response.status}"
        )

        # ScanResult was created and is awaiting OCR.
        scan = ScanResult.objects.get(scan_type="ocr")
        assert scan.status == "awaiting_ocr"
        assert scan.scanned_by == staff_user

        desktop.close()
        phone.close()

    def test_a_list_asked_for_before_a_photo_is_sent_keeps_the_photo(
        self, page, live_server, staff_user
    ):
        """The list can be asked for just before a photo is sent and
        answered just after. That answer lists the photos as they were,
        and must not replace the list the upload answered with, which
        has the new one."""
        page.goto(live_server.url + phone_path(staff_user, "title"))
        page.wait_for_url("**/ingest/scan-title/")
        expect(page.get_by_text("No photos to review")).to_be_visible()

        early = []

        def answer_after_the_photo(route):
            if early:
                # Every later ask changes nothing, so only the early
                # answer can take the photo off the list.
                route.fulfill(status=204, body="")
            else:
                # The server is asked now, before the photo is sent;
                # the page is answered once the photo is in the list.
                early.append((route, route.fetch()))

        page.route(TITLE_PAGE_POLL, answer_after_the_photo)
        page.evaluate("htmx.trigger('#title-page-results', 'refresh-list')")
        deadline = time.monotonic() + 10
        while not early and time.monotonic() < deadline:
            page.wait_for_timeout(50)
        assert early, "the page did not ask for the list"

        send_photo(page, label="Take a photo")
        card = page.locator("[id^='title-page-card-']")
        expect(card).to_be_visible()

        route, answer = early[0]
        # A page that has stopped waiting for the early answer is not
        # given it.
        if route.request.failure is None:
            route.fulfill(response=answer)
        htmx_idle(page, "title-page-results")
        assert card.count() == 1, (
            "the answer asked for before the photo was sent took it off "
            "the list"
        )

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_photo_sent_while_another_is_read_is_listed(
        self, mock_ocr, page, live_server, staff_user
    ):
        """A reading holds back the list's own requests until it is
        over, and not the next photo's upload."""
        with open(FIXTURE_IMAGE, "rb") as fh:
            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        card = page.locator(f"#title-page-card-{scan.pk}")
        expect(card).to_be_visible(timeout=10000)

        # From here the list's timer asks for nothing, so only the
        # upload's answer can put the second photo on the list.
        page.evaluate(TURN_AWAY_THE_LIST_TIMER)
        htmx_idle(page, "title-page-results")

        with ocr_held_open(mock_ocr) as reading:
            card.get_by_role("button", name="Read this photograph").click()
            assert reading.wait(timeout=15), (
                "the reading never reached the vision call"
            )
            send_photo(page)
            expect(page.locator("[id^='title-page-card-']")).to_have_count(2)

            # The list the upload answered with has the photo being read
            # as being read, not as one to read again.
            reading_row = card.get_by_role("button", name="Reading…")
            expect(reading_row).to_be_visible()
            expect(reading_row).to_be_disabled()
            expect(
                card.get_by_role("button", name="Read this photograph")
            ).to_have_count(0)

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_from_desktop_shows_metadata(
        self, mock_ocr, page, live_server, staff_user
    ):
        """A user who uploaded an image can trigger OCR from the desktop poll
        and see the editable metadata partial."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)

        # Pre-create a scan as if the phone had uploaded.
        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        # Card appears via poll.
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )

        # Read the photo; what was read appears above the list. The poll
        # is held off only until the click is sent, since what follows
        # is about the poll.
        pin_poll(page)
        with page.expect_request("**/ocr/"):
            page.get_by_role("button", name="Read this photograph").click()
        unpin_poll(page)
        expect(page.get_by_text("Read from the photo")).to_be_visible(
            timeout=10000
        )
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "Mishneh Torah"
        )

        # The metadata form must survive the list being polled again
        # without being wiped by the polling div.
        poll_answered(page, TITLE_PAGE_POLL, "title-page-results")
        expect(page.get_by_text("Read from the photo")).to_be_visible()
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "Mishneh Torah"
        )

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output == SAMPLE_OCR_RESPONSE

    @patch("ingest.views.extract_metadata_from_image")
    def test_re_run_ocr_from_metadata_form(
        self, mock_ocr, page, live_server, staff_user
    ):
        """The Read it again button on the reading form re-extracts and
        replaces the metadata."""
        mock_ocr.side_effect = [
            (
                {**SAMPLE_OCR_RESPONSE, "title_romanized": "First Title"},
                SAMPLE_USAGE,
            ),
            (
                {**SAMPLE_OCR_RESPONSE, "title_romanized": "Second Title"},
                SAMPLE_USAGE,
            ),
        ]

        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "First Title", timeout=10000
        )

        page.get_by_role("button", name="Read it again").click()
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "Second Title", timeout=10000
        )
        assert mock_ocr.call_count == 2

    @patch("ingest.views.extract_metadata_from_image")
    def test_failed_re_run_keeps_previous_reading(
        self, mock_ocr, page, live_server, staff_user
    ):
        """A re-run that fails must not erase a good extraction already
        on screen -- the form keeps showing the previous reading, with
        a notice about the failed attempt."""
        mock_ocr.side_effect = [
            (
                {**SAMPLE_OCR_RESPONSE, "title_romanized": "First Title"},
                SAMPLE_USAGE,
            ),
            (None, SAMPLE_USAGE),
        ]

        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "First Title", timeout=10000
        )

        page.get_by_role("button", name="Read it again").click()
        expect(
            page.get_by_text("Reading it again found nothing")
        ).to_be_visible(timeout=10000)
        expect(page.get_by_text("Read from the photo")).to_be_visible()
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "First Title"
        )
        assert mock_ocr.call_count == 2

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output["title_romanized"] == "First Title"

    @patch("ingest.views.extract_metadata_from_image")
    def test_discard_from_metadata_form(
        self, mock_ocr, page, live_server, staff_user
    ):
        """The Discard button on the metadata form removes the scan and
        the metadata form."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)

        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))
        image_path = scan.image.path

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_text("Read from the photo")).to_be_visible(
            timeout=10000
        )

        page.on("dialog", lambda dialog: dialog.accept())
        # The metadata form's Discard, not the one on the photo's row.
        page.get_by_role("button", name="Discard", exact=True).click()

        expect(page.get_by_text("Read from the photo")).to_have_count(0)
        scan.refresh_from_db()
        assert scan.status == "discarded"
        assert not scan.image
        assert not os.path.exists(image_path)

    def test_discard_removes_card_and_image(
        self, page, live_server, staff_user
    ):
        """Discarding from the desktop card removes the row's image and the
        card disappears."""
        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))
        image_path = scan.image.path
        assert os.path.exists(image_path)

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        # hx-confirm pops a JS confirm; auto-accept it.
        page.on("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Discard this photograph").click()

        expect(page.locator(f"#title-page-card-{scan.pk}")).to_have_count(0)
        scan.refresh_from_db()
        assert scan.status == "discarded"
        assert not scan.image
        assert not os.path.exists(image_path)

    @patch("ingest.views.extract_metadata_from_image")
    def test_ocr_button_shows_progress_while_working(
        self, mock_ocr, page, live_server, staff_user
    ):
        """The button that starts OCR reports its own progress."""
        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        card = page.locator(f"#title-page-card-{scan.pk}")
        expect(card).to_be_visible(timeout=10000)

        # From here the list's timer asks for nothing, so the click
        # cannot land on a list being swapped, and the row can change
        # only when the page asks for the list again itself.
        page.evaluate(TURN_AWAY_THE_LIST_TIMER)
        htmx_idle(page, "title-page-results")

        with ocr_held_open(mock_ocr):
            card.get_by_role("button", name="Read this photograph").click()

            # The button that started the work reports it: its label
            # becomes "Reading…" and it stops taking clicks.
            busy = card.get_by_role("button", name="Reading…")
            expect(busy).to_be_visible()
            expect(busy).to_be_disabled()

        expect(page.get_by_text("Read from the photo")).to_be_visible(
            timeout=15000
        )
        expect(page.get_by_role("button", name="Reading…")).to_have_count(0)

        # The row says its reading is open above at once, rather than
        # offer to read the photo again until the next poll. The timer
        # is turned away, so no poll of its own can have said so.
        expect(card.get_by_text("Open above")).to_be_visible()
        expect(
            card.get_by_role("button", name="Read this photograph")
        ).to_have_count(0)

    @patch("ingest.views.extract_metadata_from_image")
    def test_failed_ocr_shows_the_photo_once(
        self, mock_ocr, page, live_server, staff_user
    ):
        """A failed OCR leaves one photo on screen, not two."""
        mock_ocr.return_value = (None, SAMPLE_USAGE)

        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        page.get_by_role("button", name="Read this photograph").click()
        expect(
            page.get_by_text("Nothing could be read from this photo")
        ).to_be_visible(timeout=10000)

        expect(
            page.get_by_role(
                "img", name="The photograph, full size (opens in a new tab)"
            )
        ).to_have_count(1)
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_have_count(1)

    def test_a_site_without_a_key_does_not_blame_the_photo(
        self, page, live_server, staff_user, monkeypatch
    ):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "")
        scan = ScanResult.objects.create(
            scan_type="ocr", status="awaiting_ocr", scanned_by=staff_user
        )
        with open(FIXTURE_IMAGE, "rb") as fh:
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        read = page.get_by_role("button", name="Read this photograph")
        expect(read).to_be_visible(timeout=10000)
        pin_poll(page)
        read.click()

        expect(page.get_by_text("Title pages cannot be read")).to_be_visible(
            timeout=10000
        )
        expect(page.get_by_text("sharper")).to_have_count(0)

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_reading_with_no_fields_offers_a_retry_not_a_blank_form(
        self, mock_ocr, page, live_server, staff_user
    ):
        """A page the model read nothing from is not something to edit.

        The extraction reports it as a reading — every key present, every
        value null — rather than as a failed call. On screen it is the
        same dead end as a failed call, and a metadata form with eight
        empty boxes is a worse answer than Read it again and Discard.
        """
        mock_ocr.return_value = (dict.fromkeys(OCR_FIELDS), SAMPLE_USAGE)

        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        page.get_by_role("button", name="Read this photograph").click()
        expect(
            page.get_by_text("Nothing could be read from this photo")
        ).to_be_visible(timeout=10000)
        expect(
            page.get_by_role("button", name="Read it again")
        ).to_be_visible()
        expect(page.get_by_text("Read from the photo")).to_have_count(0)

        # The row keeps its Read button, so the photo stays workable.
        scan.refresh_from_db()
        assert scan.status == "awaiting_ocr"

    def test_retake_after_discard_shows_the_new_photo(
        self, page, live_server, staff_user
    ):
        """The card after a retake points at a different image URL.

        Phone captures share one filename, so a retake used to land on the
        URL the discarded photo had already taught the browser to cache.
        """
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.get_by_text("No photos to review")).to_be_visible()
        # The uploads put the list in place themselves.
        pin_poll(page)

        def upload():
            send_photo(page)
            card = page.locator("[id^='title-page-card-']").first
            expect(card).to_be_visible()
            return card.get_by_role(
                "img", name="The photograph, full size (opens in a new tab)"
            ).get_attribute("src")

        first_src = upload()

        page.on("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Discard this photograph").click()
        expect(page.locator("[id^='title-page-card-']")).to_have_count(0)

        second_src = upload()

        assert second_src and second_src != first_src, (
            f"retake reused the discarded photo's URL: {second_src}"
        )

    def test_a_jpeg_the_browser_cannot_decode_still_uploads(
        self, page, live_server, staff_user
    ):
        """The client-side resize saves bandwidth; it is not a condition
        of sending. A browser that fails to decode the file cannot resize
        it, says so, and sends it as taken.
        """
        page.add_init_script(
            "window.createImageBitmap = () => Promise.reject(new Error('no'))"
        )
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        # The notice is cleared once the photo is in, so the upload is
        # held at the network until the notice has been seen.
        held = []
        page.route(UPLOAD, lambda route: held.append(route))
        with page.expect_request(UPLOAD):
            page.get_by_label("Take or choose a photo").set_input_files(
                FIXTURE_IMAGE
            )
        expect(page.get_by_role("alert")).to_contain_text(
            "could not read the image"
        )
        (upload,) = held
        with page.expect_response(UPLOAD):
            upload.continue_()
        expect(page.locator("[id^='title-page-card-']")).to_be_visible()

        scan = ScanResult.objects.get(scan_type="ocr")
        assert scan.image.name.endswith(".jpg"), scan.image.name

    def test_a_file_that_is_no_photograph_is_refused_with_a_reason(
        self, page, live_server, staff_user
    ):
        """The browser cannot tell a damaged JPEG from one it does not
        support, so it sends either, and the server looks inside."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        send_photo(
            page,
            files=[
                {
                    "name": "title-page.jpg",
                    "mimeType": "image/jpeg",
                    "buffer": b"not a photograph",
                }
            ],
        )

        expect(page.get_by_role("alert")).to_contain_text(
            "not a JPEG photograph"
        )
        expect(page.get_by_text("No photos to review")).to_be_visible()
        assert not ScanResult.objects.exists()

    def test_undecodable_non_jpeg_is_refused_with_a_reason(
        self, page, live_server, staff_user
    ):
        """A file that is neither decodable nor JPEG is refused out loud.

        Sending it would store bytes the OCR call cannot describe, since
        it declares image/jpeg for whatever it is handed.
        """
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        page.get_by_label("Take or choose a photo").set_input_files(
            files=[
                {
                    "name": "IMG_0042.heic",
                    "mimeType": "image/heic",
                    "buffer": b"not decodable as an image",
                }
            ],
        )

        error = page.get_by_role("alert")
        expect(error).to_contain_text("choose a JPEG")
        assert ScanResult.objects.count() == 0

    def test_the_records_fit_beside_the_qr_code(
        self, page, live_server, staff_user
    ):
        """The results share a row with the code, and take the width that
        is left rather than run under it or off the screen."""
        page.set_viewport_size({"width": 1280, "height": 800})

        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="pending",
                ocr_output=SAMPLE_OCR_RESPONSE,
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)

        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(records=WIDE_CANDIDATES),
                "LC": CascadeResult(records=[]),
            }

            page.goto(f"{live_server.url}/ingest/scan-title/")
            expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
                timeout=10000
            )
            pin_poll(page)
            page.get_by_role(
                "button", name="Open what was read from this photograph"
            ).click()
            expect(page.get_by_text("Read from the photo")).to_be_visible(
                timeout=10000
            )
            page.get_by_role("button", name="Search catalogs").click()
            use = page.get_by_role("link", name="Use this record")
            expect(use.first).to_be_visible(timeout=10000)

        expect(use).to_have_count(len(WIDE_CANDIDATES))
        code = page.get_by_alt_text("QR code").bounding_box()
        for link in use.all():
            box = link.bounding_box()
            assert box["x"] + box["width"] <= code["x"]
        assert page.evaluate("document.documentElement.scrollWidth") == 1280

    def test_candidate_results_show_matched_cascade_step(
        self, page, live_server, staff_user
    ):
        """A broad title-only fallback is labeled as such in the results
        header, rather than looking identical to a precise match on
        publisher, place, and date."""
        with open(FIXTURE_IMAGE, "rb") as fh:
            from django.core.files.base import ContentFile

            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="pending",
                ocr_output=SAMPLE_OCR_RESPONSE,
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)

        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(
                    query_used='alma.title="Mishneh Torah"',
                    step="title",
                    records=WIDE_CANDIDATES[:1],
                ),
                "LC": CascadeResult(records=[]),
            }

            page.goto(f"{live_server.url}/ingest/scan-title/")
            expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
                timeout=10000
            )
            pin_poll(page)
            page.get_by_role(
                "button", name="Open what was read from this photograph"
            ).click()
            expect(page.get_by_text("Read from the photo")).to_be_visible(
                timeout=10000
            )
            page.get_by_role("button", name="Search catalogs").click()
            page.get_by_text("How each catalog was searched").click()

        searched = page.get_by_role("listitem")
        expect(searched.filter(has_text="NLI:")).to_contain_text(
            'matched on title, with alma.title="Mishneh Torah"'
        )
        expect(searched.filter(has_text="LC:")).to_contain_text(
            "nothing matched"
        )

    def test_a_password_sign_in_can_choose_a_photo(
        self, page, live_server, staff_user
    ):
        """A phone signed in with a password gets the button a computer
        does. With capture set, a phone's browser opens the camera and
        offers no way to the photos already taken."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")

        button = page.get_by_label("Take or choose a photo")
        expect(button).to_have_count(1)
        assert button.get_attribute("capture") is None

    @patch("ingest.views.extract_metadata_from_image")
    def test_reading_again_once_the_book_is_added_says_so(
        self, mock_ocr, page, live_server, staff_user
    ):
        """The book was added from another device, and its photo could
        not be moved to the record, so the scan still has it."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        with open(FIXTURE_IMAGE, "rb") as fh:
            scan = ScanResult.objects.create(
                scan_type="ocr", status="awaiting_ocr", scanned_by=staff_user
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_label("Title (romanized)")).to_have_value(
            "Mishneh Torah", timeout=10000
        )

        record = Record.objects.create(title="משנה תורה")
        ScanResult.objects.filter(pk=scan.pk).update(
            status="confirmed", created_record=record
        )
        page.get_by_role("button", name="Read it again").click()

        expect(
            page.get_by_text("This book has been added to the catalog.")
        ).to_be_visible()
        assert mock_ocr.call_count == 1
        scan.refresh_from_db()
        assert scan.status == "confirmed"
        page.goto(f"{live_server.url}/ingest/queue/")
        expect(page.get_by_text("No pending scans to review.")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestTheDetailsRead:
    """What was read can be corrected, the year above all."""

    @pytest.fixture
    def form(self, page, live_server, staff_user):
        ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output={
                **SAMPLE_OCR_RESPONSE,
                "date": 'שנת תש"ע לפ"ק',
                "edition": "הוצאה חדשה",
            },
            scanned_by=staff_user,
        )
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        open_it = page.get_by_role(
            "button", name="Open what was read from this photograph"
        )
        expect(open_it).to_be_visible(timeout=10000)
        pin_poll(page)
        open_it.click()
        return page

    def test_a_hebrew_year_is_shown_in_gregorian_years(self, form):
        date = form.get_by_label("Date, as printed")
        expect(date).to_have_value('שנת תש"ע לפ"ק')
        expect(form.get_by_text("2009 or 2010")).to_be_visible()

        date.fill("תשסח")
        expect(form.get_by_text("2007 or 2008")).to_be_visible()
        date.fill("1998")
        expect(form.get_by_text("2007 or 2008")).to_have_count(0)

    def test_what_is_corrected_is_what_is_searched_for(self, form):
        form.get_by_label("Date, as printed").fill("תשסט")
        form.get_by_label("Edition").fill("מהדורה שניה")
        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(records=WIDE_CANDIDATES[:1]),
                "LC": CascadeResult(),
            }
            form.get_by_role("button", name="Search catalogs").click()
            searched = form.get_by_text("Searched for")
            expect(searched).to_contain_text("תשסט (2008 or 2009)")
            expect(searched).to_contain_text("מהדורה שניה")
        (metadata,) = search.call_args.args
        assert metadata["date"] == "תשסט"
        assert metadata["edition"] == "מהדורה שניה"


@pytest.mark.django_db(transaction=True)
class TestSharedOCRProgress:
    """A run of OCR must be visible on the device that did not start it."""

    def _staged_scan(self, staff_user):
        from django.core.files.base import ContentFile

        with open(FIXTURE_IMAGE, "rb") as fh:
            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))
        return scan

    @patch("ingest.views.extract_metadata_from_image")
    def test_desktop_sees_reading_while_phone_runs_ocr(
        self, mock_ocr, browser, live_server, staff_user
    ):
        """The whole point of the lease.

        Before it existed the desktop kept a live Read button through
        the entire run, and pressing it spent a second vision call on
        the same image.
        """
        scan = self._staged_scan(staff_user)

        desktop = browser.new_context()
        desktop_page = desktop.new_page()
        login(desktop_page, live_server)
        desktop_page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(
            desktop_page.locator(f"#title-page-card-{scan.pk}")
        ).to_be_visible(timeout=10000)

        phone = browser.new_context()
        phone_page = phone.new_page()
        phone_page.goto(live_server.url + phone_path(staff_user, "title"))
        phone_page.wait_for_url("**/ingest/scan-title/")
        expect(
            phone_page.locator(f"#title-page-card-{scan.pk}")
        ).to_be_visible(timeout=10000)

        # The phone is only the actor here; the desktop's poll is the
        # subject and keeps running.
        pin_poll(phone_page)

        phone_posts = OCRPosts(phone_page)

        with ocr_held_open(mock_ocr) as ocr_reached:
            # Phone starts the run and does not wait for it.
            phone_page.get_by_role(
                "button", name="Read this photograph"
            ).click(no_wait_after=True)
            assert ocr_reached.wait(timeout=15), (
                "the phone's request never reached the vision call: "
                f"{phone_posts}"
            )

            # Desktop learns about it on its next poll. The run is held
            # open until this passes, so the wait is bounded by the poll
            # alone and cannot lose a race against the run finishing.
            reading = desktop_page.locator(
                f"#title-page-card-{scan.pk}"
            ).get_by_role("button", name="Reading…")
            expect(reading).to_be_visible(timeout=15000)
            expect(reading).to_be_disabled()

        # And once the run finishes the desktop moves on with it.
        expect(
            desktop_page.locator(f"#title-page-card-{scan.pk}").get_by_role(
                "button", name="Open what was read from this photograph"
            )
        ).to_be_visible(timeout=20000)

        assert mock_ocr.call_count == 1

        desktop.close()
        phone.close()

    @patch("ingest.views.extract_metadata_from_image")
    def test_search_button_shows_its_own_progress(
        self, mock_ocr, page, live_server, staff_user, steps
    ):
        """The catalog search runs 7-12s; the button says so itself."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._staged_scan(staff_user)
        scan.status = "pending"
        scan.ocr_output = SAMPLE_OCR_RESPONSE
        scan.save(update_fields=["status", "ocr_output"])

        login(page, live_server)

        nli, lc = catalogs.CATALOGS[:2]

        def slow_search(_metadata, progress=None, again=False):
            progress(nli, None)
            progress(lc, None)
            steps.hold()
            progress(nli, CascadeResult(records=WIDE_CANDIDATES[:2]))
            steps.hold()
            return {"NLI": CascadeResult(records=WIDE_CANDIDATES[:2])}

        with patch("ingest.views.title_search", side_effect=slow_search):
            page.goto(f"{live_server.url}/ingest/scan-title/")
            expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
                timeout=10000
            )
            pin_poll(page)
            page.get_by_role(
                "button", name="Open what was read from this photograph"
            ).click()
            expect(page.get_by_text("Read from the photo")).to_be_visible(
                timeout=10000
            )

            page.get_by_role("button", name="Search catalogs").click(
                no_wait_after=True
            )

            # The button itself carries the state and stops taking clicks.
            busy = page.get_by_role("button", name="Searching…")
            expect(busy).to_be_visible()
            expect(busy).to_be_disabled()
            # Beside it, how long the search has been running.
            expect(
                page.get_by_text(re.compile(r"^Asking the catalogs · \d+s$"))
            ).to_be_visible()
            # Beside it, each catalog being asked, and then what it said.
            expect(
                page.get_by_text("National Library of Israel: asking…")
            ).to_be_visible()
            expect(
                page.get_by_text("Library of Congress: asking…")
            ).to_be_visible()
            steps.release()
            expect(
                page.get_by_text("National Library of Israel: found 2 records")
            ).to_be_visible()
            steps.release()

            expect(
                page.get_by_role("link", name="Use this record").first
            ).to_be_visible(timeout=15000)


@pytest.mark.django_db(transaction=True)
class TestConcurrentDeviceFeedback:
    """A refused action has to say so; silence reads as a broken button."""

    def _staged_scan(self, staff_user):
        from django.core.files.base import ContentFile

        with open(FIXTURE_IMAGE, "rb") as fh:
            scan = ScanResult.objects.create(
                scan_type="ocr",
                status="awaiting_ocr",
                scanned_by=staff_user,
            )
            scan.image.save("blank.jpg", ContentFile(fh.read()))
        return scan

    @patch("ingest.views.extract_metadata_from_image")
    def test_second_device_is_told_ocr_is_already_running(
        self, mock_ocr, browser, live_server, staff_user
    ):
        scan = self._staged_scan(staff_user)

        phone = browser.new_context()
        phone_page = phone.new_page()
        phone_page.goto(live_server.url + phone_path(staff_user, "title"))
        phone_page.wait_for_url("**/ingest/scan-title/")
        expect(
            phone_page.locator(f"#title-page-card-{scan.pk}")
        ).to_be_visible(timeout=10000)

        desktop = browser.new_context()
        desktop_page = desktop.new_page()
        login(desktop_page, live_server)
        desktop_page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(
            desktop_page.locator(f"#title-page-card-{scan.pk}")
        ).to_be_visible(timeout=10000)

        # Neither poll is the subject here. What is under test is a
        # device acting on a view that has not caught up, so the desktop
        # is held at the state it had before the phone started -- a poll
        # that caught up would take away the stale button the test has
        # to click. Whether the desktop's poll does eventually show the
        # lease is the sibling test's assertion.
        pin_poll(phone_page)
        pin_poll(desktop_page)

        phone_posts = OCRPosts(phone_page)

        with ocr_held_open(mock_ocr) as ocr_reached:
            # Phone starts the run.
            phone_page.get_by_role(
                "button", name="Read this photograph"
            ).click(no_wait_after=True)
            # The lease has to be taken before the desktop clicks, or the
            # second click is not the second click.
            assert ocr_reached.wait(timeout=15), (
                "the phone's request never reached the vision call: "
                f"{phone_posts}"
            )

            # Desktop clicks on its stale view. The request is refused,
            # and the refusal has to be visible.
            desktop_page.get_by_role(
                "button", name="Read this photograph"
            ).click(no_wait_after=True)
            expect(
                desktop_page.locator("#title-page-metadata")
            ).to_contain_text("already being read", timeout=15000)

        assert mock_ocr.call_count == 1

        desktop.close()
        phone.close()

    @patch("ingest.views.extract_metadata_from_image")
    def test_user_is_told_when_the_daily_cap_is_reached(
        self, mock_ocr, page, live_server, staff_user, settings
    ):
        """A capped user is mid-workflow with a photo they just took --
        an unexplained failure would be the worst outcome, so the
        refusal has to say what happened and when it clears."""
        settings.OCR_DAILY_CALL_CAP = 1
        APIUsageLog.objects.create(
            api="ocr", user=staff_user, input_tokens=1, output_tokens=1
        )
        scan = self._staged_scan(staff_user)

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        pin_poll(page)

        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_text("Today's limit")).to_be_visible(timeout=10000)
        expect(
            page.get_by_text(
                f"Try again after midnight, {settings.TIME_ZONE} time."
            )
        ).to_be_visible()

        # Refused before it ever reached the vision call.
        mock_ocr.assert_not_called()
        scan.refresh_from_db()
        assert scan.status == "awaiting_ocr"
        assert scan.ocr_started_at is None


@pytest.mark.django_db(transaction=True)
class TestTitlePageImageOnRecordPage:
    """Confirming a title-page scan has to leave the photo somewhere a
    person looking at the record can see it, not on a ScanResult
    nothing shows again.
    """

    CANDIDATE: ClassVar[dict[str, str]] = {
        "title": "Mishneh Torah",
        "author": "Maimonides",
        "date": "1862",
        "publisher": "Romm",
        "place": "Vilna",
        "source_catalog": "NLI",
    }

    def test_confirming_a_title_page_scan_shows_the_image(
        self, page, live_server, staff_user
    ):
        scan = ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output=SAMPLE_OCR_RESPONSE,
            candidate_records=[self.CANDIDATE],
            scanned_by=staff_user,
        )
        with open(FIXTURE_IMAGE, "rb") as fh:
            scan.image.save("blank.jpg", ContentFile(fh.read()))

        login(page, live_server)
        add_from_queue(page, live_server)
        page.get_by_role("status").get_by_role("link").click()

        record = Record.objects.get(title="Mishneh Torah")
        title_page_image = record.title_page_images.get()
        assert title_page_image.staged is False

        img = page.get_by_role("img", name=f"Title page of {record.title}")
        expect(img).to_be_visible()
        img_src = img.get_attribute("src")
        assert img_src and img_src.startswith("/media/title-pages/"), (
            f"image src looks wrong: {img_src!r}"
        )
        img_response = page.request.get(f"{live_server.url}{img_src}")
        assert img_response.status == 200, (
            f"image url {img_src} returned {img_response.status}"
        )

        # The staging copy is gone; the record's copy is the only one.
        scan.refresh_from_db()
        assert not scan.image
