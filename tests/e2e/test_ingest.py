"""End-to-end tests for ingest workflows."""

import re
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from sources.sru import SRUResult
from tests.candidates import answers, named, published_by
from tests.e2e.conftest import add_new, login
from tests.test_marc import (
    DNB_SRU_XML,
    LC_INTERLEAVED_SRU_XML,
    LC_SUBJECTS_SRU_XML,
)

K10PLUS_ANSWER = (
    Path(__file__).parents[1] / "fixtures" / "sru" / "new_ideas_k10plus.xml"
).read_text()

# Simulated ISBN lookup result (what sources.cascade.isbn_lookup returns)
MOCK_ISBN_RESULT = {
    "NLI": [
        {
            "title": "The social life of information /",
            "title_romanized": None,
            "authors": [named("Brown, John Seely"), named("Duguid, Paul")],
            "publishers": [
                published_by("Harvard Business School Press", "Boston")
            ],
            "place": "Boston :",
            "date": "c2000.",
            "language": "eng",
            "isbn": "0875847625",
            "subjects": ["Information society", "Information technology"],
            "lccn": "99049068",
            "oclc": "42475952",
            "lc_classification": "HM851 .B76 2000",
            "dewey_classification": "303.48/33",
            "series_title": None,
            "series_volume": None,
            "source_marc": None,
        }
    ],
    "LC": [],
}


# A German candidate. MARC 008/35-37 says `ger`, not `deu`, and pycountry
# finds that only under `bibliographic`.
MOCK_GERMAN_ISBN_RESULT = {
    "NLI": [
        {
            "title": "Der Zauberberg",
            "title_romanized": None,
            "authors": [named("Mann, Thomas")],
            "publishers": [published_by("S. Fischer", "Berlin")],
            "place": "Berlin :",
            "date": "1924.",
            "language": "ger",
            "isbn": "9783100480323",
            "subjects": ["German fiction"],
            "lccn": None,
            "oclc": None,
            "lc_classification": None,
            "dewey_classification": None,
            "series_title": None,
            "series_volume": None,
            "source_marc": None,
        }
    ],
    "LC": [],
}


@pytest.mark.django_db(transaction=True)
class TestIngestLanding:
    def test_ingest_root_shows_the_review_queue(
        self, page, live_server, staff_user
    ):
        """The landing page renders the queue itself rather than three
        cards duplicating the mode bar above them."""
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="0875847625",
            candidate_records=[dict(MOCK_ISBN_RESULT["NLI"][0])],
            scanned_by=staff_user,
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/")

        expect(page.locator("h1")).to_contain_text("Review queue")
        expect(page.get_by_text("ISBN 0875847625 · ")).to_be_visible()

    def test_ingest_root_empty_state(self, page, live_server, staff_user):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/")
        expect(page.get_by_text("No pending scans")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestISBNIngestFlow:
    def test_isbn_scan_page_loads(self, page, live_server, staff_user):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        expect(page.locator("h1")).to_contain_text("Scan or enter an ISBN")
        expect(page.locator('input[name="isbn"]')).to_be_visible()

    @patch("ingest.views.isbn_lookup")
    def test_candidate_marc_never_reaches_the_page(
        self, mock_lookup, page, live_server, staff_user
    ):
        """The button only names the scan and the candidate. What the parser
        extracted, MARC included, stays on the server."""
        candidate = dict(MOCK_ISBN_RESULT["NLI"][0])
        candidate["source_marc"] = {"marker": "MARC-PAYLOAD-MARKER"}
        mock_lookup.return_value = answers(
            {
                "NLI": [candidate],
                "LC": [],
            }
        )
        ensure_fts_table()

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        page.fill('input[name="isbn"]', "0875847625")
        page.click('button:text("Look up")')
        page.wait_for_selector(
            "text=The social life of information", timeout=10000
        )

        assert "MARC-PAYLOAD-MARKER" not in page.content()

    @patch("ingest.views.isbn_lookup")
    def test_full_isbn_flow(self, mock_lookup, page, live_server, staff_user):
        """Test the complete ISBN → candidates → confirm → record flow."""
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        ensure_fts_table()

        login(page, live_server)

        # Go to ISBN scan page
        page.goto(f"{live_server.url}/ingest/scan/")

        # Enter an ISBN
        page.fill('input[name="isbn"]', "0875847625")
        page.click('button:text("Look up")')

        # Wait for candidates to appear
        page.wait_for_selector(
            "text=The social life of information", timeout=10000
        )

        page.get_by_role("link", name="Use this record").click()

        expect(page.get_by_role("heading", level=1)).to_have_text(
            "The social life of information"
        )
        card = page.get_by_role("article")
        for text in (
            "Brown, John Seely",
            "Duguid, Paul",
            "Information society",
            "0875847625",
        ):
            expect(card).to_contain_text(text)

        add_new(page, "Shelf", "Floor 2, Room A")
        page.get_by_role("button", name="Add to catalog").click()

        # Back to scan the next one, with a link to this one.
        page.wait_for_url("**/ingest/scan/")
        page.get_by_role("status").get_by_role("link").click()
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "The social life of information"
        )

        # Verify the record was created with all data
        record = Record.objects.get(title__contains="social life")
        assert record.authors.count() == 2
        assert record.subjects.count() == 2
        assert record.publishers.count() == 1
        assert record.locations.count() == 1
        assert record.locations.first().label == "Floor 2, Room A"
        assert record.external_identifiers.filter(
            identifier_type="ISBN"
        ).exists()
        assert record.external_identifiers.filter(
            identifier_type="LCCN"
        ).exists()

    @patch("ingest.views.isbn_lookup")
    def test_confirm_shows_language_name(
        self, mock_lookup, page, live_server, staff_user
    ):
        """The confirm page names the language rather than showing its code."""
        mock_lookup.return_value = answers(MOCK_GERMAN_ISBN_RESULT)
        ensure_fts_table()

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        page.fill('input[name="isbn"]', "9783100480323")
        page.click('button:text("Look up")')

        page.get_by_role("link", name="Use this record").click()
        expect(page.get_by_text("In German.")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestManualEntryFlow:
    def test_manual_entry_creates_record(self, page, live_server, staff_user):
        ensure_fts_table()
        login(page, live_server)

        page.goto(f"{live_server.url}/ingest/new/")
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Enter a record manually"
        )

        # Fill the form
        page.fill("#id_title", "Test Manual Entry Book")
        add_new(page, "Add a person", "Test Author")
        page.fill("#id_date_of_publication", "2020")
        page.fill("#id_place_of_publication", "New York")
        add_new(page, "Publisher", "Test Publisher")
        add_new(page, "Shelf", "Shelf B-3")

        page.click('button:text("Add record")')

        # The form is there again, empty, for the next book.
        added = page.get_by_role("status").filter(has_text="Added ")
        expect(added).to_contain_text("Added Test Manual Entry Book")
        expect(page).to_have_url(f"{live_server.url}/ingest/new/")
        expect(page.get_by_label("Title", exact=True)).to_have_value("")
        expect(page.get_by_text("Test Author")).to_have_count(0)

        added.get_by_role("link", name="Test Manual Entry Book").click()
        expect(
            page.get_by_role("heading", level=1, name="Test Manual Entry Book")
        ).to_be_visible()

        # Verify record created
        record = Record.objects.get(title="Test Manual Entry Book")
        assert record.authors.first().name == "Test Author"
        assert record.locations.first().label == "Shelf B-3"

    def test_the_form_sent_twice_lands_on_the_one_record(
        self, page, live_server, staff_user
    ):
        """The same form arriving twice, as it does after Back and send
        again in a browser that keeps the page as it was left, leads to
        the record it added. The browser here keeps no such page, so the
        test sends the form's post a second time itself."""
        ensure_fts_table()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")

        def sent_twice(route):
            if route.request.method == "POST":
                route.fetch(max_redirects=0)
            route.continue_()

        page.route("**/ingest/new/", sent_twice)
        page.get_by_label("Title", exact=True).fill("A book sent twice")
        page.get_by_role("button", name="Add record").click()

        expect(
            page.get_by_role("heading", level=1, name="A book sent twice")
        ).to_be_visible()
        assert Record.objects.filter(title="A book sent twice").count() == 1

    def test_a_second_press_while_the_form_is_on_its_way_sends_nothing(
        self, page, live_server, staff_user
    ):
        ensure_fts_table()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")
        sent = []
        page.route(
            "**/ingest/new/",
            lambda route: (
                sent.append(route)
                if route.request.method == "POST"
                else route.continue_()
            ),
        )
        page.get_by_label("Title", exact=True).fill("A book pressed twice")
        button = page.get_by_role("button", name="Add record")
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        middle = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

        # The first post is held back, as on a slow connection, and the
        # mouse presses where the button is without waiting for it.
        with page.expect_request(
            lambda request: (
                request.method == "POST"
                and request.url.endswith("/ingest/new/")
            )
        ):
            page.mouse.click(*middle)
        page.mouse.click(*middle)

        # A second post would replace the first, which then could not
        # bring the page that says the book was added.
        sent[0].continue_()
        expect(
            page.get_by_role("status").filter(has_text="Added ")
        ).to_contain_text("Added A book pressed twice")
        assert len(sent) == 1
        assert Record.objects.filter(title="A book pressed twice").count() == 1

    def test_back_to_a_form_loaded_again_finds_it_empty(
        self, page, live_server, staff_user
    ):
        """Filled in again with what was typed, a form loaded again would
        send it as another book."""
        ensure_fts_table()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")
        title = page.get_by_label("Title", exact=True)
        title.fill("A book entered once")
        page.get_by_role("button", name="Add record").click()
        expect(
            page.get_by_role("status").filter(has_text="Added ")
        ).to_contain_text("Added A book entered once")

        page.go_back()

        expect(
            page.get_by_role(
                "heading", level=1, name="Enter a record manually"
            )
        ).to_be_visible()
        expect(title).to_have_value("")

    def test_edit_form_shows_language_name(
        self, page, live_server, staff_user, german_record
    ):
        """The language box on the entry form names the stored code."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/edit/{german_record.record_id}/")

        expect(
            page.get_by_role("button", name="Remove German")
        ).to_be_visible()

    def test_short_fields_sit_side_by_side_on_a_wide_screen(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size({"width": 1280, "height": 900})
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")

        title = page.get_by_label("Title", exact=True).bounding_box()
        romanized = page.get_by_label("Title (romanized)").bounding_box()
        assert romanized["y"] == title["y"]
        assert romanized["x"] >= title["x"] + title["width"]

    def test_the_form_is_one_column_on_a_phone(
        self, page, live_server, staff_user
    ):
        page.set_viewport_size({"width": 390, "height": 844})
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")

        title = page.get_by_label("Title", exact=True).bounding_box()
        romanized = page.get_by_label("Title (romanized)").bounding_box()
        assert romanized["y"] > title["y"] + title["height"]
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth"
            " - document.documentElement.clientWidth"
        )
        assert overflow <= 0, f"page scrolls sideways by {overflow}px"

    def test_manual_entry_validation(self, page, live_server, staff_user):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")

        # Submit without title — browser native validation prevents submit
        # so we should still be on the same page
        page.click('button:text("Add record")')
        expect(page).to_have_url(f"{live_server.url}/ingest/new/")


@pytest.mark.django_db(transaction=True)
class TestRecordManagement:
    def test_edit_record(self, page, live_server, staff_user, sample_record):
        login(page, live_server)
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )

        page.get_by_role("link", name="Edit", exact=True).click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "Edit record"
        )
        # The page names the record it edits, and leads back to it.
        expect(
            page.get_by_role("link", name="The social life of information")
        ).to_have_attribute(
            "href", f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )

        page.get_by_label("Title", exact=True).fill("Updated Title")
        page.get_by_role("button", name="Save changes").click()

        # Should redirect to detail with new title
        page.wait_for_url("**/catalog/**")
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "Updated Title"
        )

        # Verify DB
        sample_record.refresh_from_db()
        assert sample_record.title == "Updated Title"


@pytest.mark.django_db(transaction=True)
class TestMarcParsingOnConfirmPage:
    """What the parser makes of a MARC record is what the user reads.

    These drive the ISBN flow with the SRU response stubbed rather than
    the lookup result, so sources.marc does its real work in between.
    The records come from the parser's own tests: one copy of each
    record shape, exercised at both levels.
    """

    @pytest.fixture
    def only_found_at(self, monkeypatch):
        """One catalog gives this answer, and the rest cannot be reached."""

        def answer(code, xml):
            def client_for(catalog):
                found = SRUResult(success=False, error="no match")
                if catalog.code == code:
                    found = SRUResult(success=True, data=xml)
                return Mock(search=Mock(return_value=found))

            monkeypatch.setattr("sources.cascade.client_for", client_for)

        return answer

    def _look_up(self, page, live_server, isbn):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        page.fill('input[name="isbn"]', isbn)
        page.click('button:text("Look up")')
        page.get_by_role("link", name="Use this record").click()
        page.wait_for_url("**/ingest/confirm/**")

    def test_no_non_sorting_delimiters_reach_the_page(
        self, page, live_server, staff_user, only_found_at
    ):
        only_found_at("DNB", DNB_SRU_XML)
        ensure_fts_table()

        self._look_up(page, live_server, "9783123456787")

        title = page.get_by_role("heading", level=1).inner_text()
        assert "The Complete Piano Etudes" in title
        assert not any(0x80 <= ord(char) <= 0x9F for char in title)

        series = page.get_by_text("Klavierbibliothek").first.inner_text()
        assert not any(0x80 <= ord(char) <= 0x9F for char in series)

    def test_a_book_only_a_catalog_of_last_resort_has(
        self, page, live_server, staff_user, only_found_at
    ):
        only_found_at("K10PLUS", K10PLUS_ANSWER)
        ensure_fts_table()

        self._look_up(page, live_server, "9780452265332")
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "New ideas from dead economists : an introduction to modern"
        )
        page.get_by_role("button", name="Add to catalog").click()
        page.get_by_role("status").get_by_role("link").click()

        expect(page.get_by_role("main")).to_contain_text(
            "K10plus union catalog"
        )
        assert Record.objects.get().source_catalog == "K10PLUS"

    def test_subjects_and_notes_come_in_the_catalogers_order(
        self, page, live_server, staff_user, only_found_at
    ):
        only_found_at("LC", LC_INTERLEAVED_SRU_XML)
        ensure_fts_table()

        self._look_up(page, live_server, "9780123456786")

        expect(page.get_by_role("article")).to_contain_text(
            re.compile(
                r"1\.\s+Jewish philosophy -- History\s+"
                r"2\.\s+Maimonides, Moses, 1135-1204\s+"
                r"3\.\s+Egypt -- Intellectual life\s+"
                r"4\.\s+Judaism"
            )
        )

        page.get_by_role("button", name="Add to catalog").click()
        page.get_by_role("status").get_by_role("link").click()

        expect(page.get_by_role("main")).to_contain_text(
            re.compile(
                r"Translated from the Arabic\.\s+"
                r"Includes bibliographical references\.\s+"
                r"Index of names\."
            )
        )

    def test_each_subject_listed_once_with_its_subdivisions(
        self, page, live_server, staff_user, only_found_at
    ):
        only_found_at("LC", LC_SUBJECTS_SRU_XML)
        ensure_fts_table()

        self._look_up(page, live_server, "9780123456786")

        expect(page.get_by_role("article")).to_contain_text(
            re.compile(
                r"1\.\s+Jews -- Israel -- History\s+"
                r"2\.\s+Jews -- Social life and customs\s+"
                r"3\.\s+Judaism\s+"
                r"4\.\s+Jews\s+"
                r"5\.\s+Passover -- Juvenile literature"
            )
        )

        page.get_by_role("button", name="Add to catalog").click()
        page.get_by_role("status").get_by_role("link").click()

        record = Record.objects.get(title__contains="Jewish life")
        assert sorted(record.subjects.values_list("heading", flat=True)) == [
            "Jews",
            "Jews -- Israel -- History",
            "Jews -- Social life and customs",
            "Judaism",
            "Passover -- Juvenile literature",
        ]
        expect(page.locator("text=Jews -- Israel -- History")).to_be_visible()
