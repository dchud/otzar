"""Open Library, asked for an ISBN that no catalog has, and the record
added from what it gives.

The answers in ``tests/fixtures/openlibrary/`` are Open Library's own,
saved: ``books-<isbn>.json`` from the books API, ``edition-<isbn>.json``
the edition's record, which ``/isbn/<isbn>.json`` leads to. No test
reaches Open Library.
"""

import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from django.test import override_settings
from django.urls import reverse
from django.utils.html import strip_tags

from catalog.models import ExternalIdentifier, Record
from catalog.results import record_url
from catalog.search import ensure_fts_table
from ingest.candidates import as_record, control_number, identifiers
from ingest.cards import lay_out, sources
from ingest.models import ScanResult
from ingest.views import _create_record_from_candidate
from sources import openlibrary
from sources.marc import CENTURY, DECADE, YEAR, parse_record
from sources.openlibrary import (
    BOOKS_API,
    look_up,
    publication_year,
    read_edition,
    user_agent,
)
from sources.sru import SRUResult
from tests.candidates import marc_record
from tests.scans import scan_with

FIXTURES = Path(__file__).parent / "fixtures" / "openlibrary"
ALBOM, JAMES = "0937247545", "0743227220"
EDITION_KEYS = {ALBOM: "OL8414660M", JAMES: "OL22378020M"}


def _saved(name):
    return (FIXTURES / name).read_text()


def _book(isbn):
    """The books API's entry for *isbn*."""
    return json.loads(_saved(f"books-{isbn}.json"))[f"ISBN:{isbn}"]


def _edition(isbn, **changes):
    return {**json.loads(_saved(f"edition-{isbn}.json")), **changes}


def _read(isbn, **changes):
    return {
        **read_edition(_book(isbn), _edition(isbn, **changes)),
        "source_catalog": "OPENLIB",
    }


# --- Reading an edition ---


class TestWhatIsRead:
    def test_an_edition_only_open_library_has(self):
        record = _read(ALBOM)
        assert record["title"] == "Live Albom II"
        assert record["statement_of_responsibility"] is None
        assert record["authors"] == [
            {"name": "Mitch Albom", "name_romanized": "", "roles": []}
        ]
        assert record["publishers"] == [
            {"name": "Detroit Free Press", "place": ""}
        ]
        assert record["place"] is None
        assert record["date"] == "1990"
        assert (record["year"], record["year_precision"]) == (1990, YEAR)
        assert record["physical_description"] == []
        assert record["language"] == "eng"
        assert [isbn["value"] for isbn in record["isbns"]] == [
            "9780937247549",
            ALBOM,
        ]
        assert record["isbn"] == "9780937247549"
        assert record["lccn"] is None
        assert record["control_number"] == "OL8414660M"

    def test_an_edition_made_from_a_catalog_record(self):
        record = _read(JAMES)
        assert record["title"] == (
            "The new Bill James historical baseball abstract"
        )
        assert record["statement_of_responsibility"] == "Bill James."
        assert [a["name"] for a in record["authors"]] == ["Bill James"]
        assert record["publishers"] == [
            {"name": "Free Press", "place": "New York"}
        ]
        assert record["place"] == "New York"
        assert (record["year"], record["year_precision"]) == (2003, YEAR)
        assert record["physical_description"] == ["x, 1012 p."]
        assert record["language"] == "eng"
        assert record["isbns"] == [{"value": JAMES, "qualifier": ""}]
        assert record["control_number"] == "OL22378020M"
        assert record["edition"] == ["[2003 ed.]"]
        assert record["oclc"] == "52241796"
        assert record["lc_classification"] == "GV863.A1 J36 2003"
        assert record["dewey_classification"] is None

    def test_an_edition_statement_keeps_its_abbreviation(self):
        assert _read(JAMES, edition_name="2nd ed.")["edition"] == ["2nd ed."]

    @pytest.mark.parametrize(
        "numbers", [["ocm52241796"], ["052241796"], ["", "52241796"]]
    )
    def test_the_oclc_number_is_written_as_worldcat_writes_it(self, numbers):
        record = _read(JAMES, oclc_numbers=numbers)
        assert record["oclc"] == "52241796"

    def test_the_dewey_number_where_there_is_one(self):
        record = _read(ALBOM, dewey_decimal_class=["977.4"])
        assert record["dewey_classification"] == "977.4"
        assert record["edition"] == []
        assert record["oclc"] is None

    def test_a_subtitle_follows_the_title(self):
        record = _read(JAMES, subtitle="the classic, completely revised")
        assert record["title"] == (
            "The new Bill James historical baseball abstract : the classic, "
            "completely revised"
        )

    def test_the_lccn_where_there_is_one(self):
        assert _read(JAMES, lccn=["2001054905"])["lccn"] == "2001054905"

    def test_the_count_of_pages_without_a_pagination(self):
        record = _read(ALBOM, number_of_pages=127)
        assert record["physical_description"] == ["127 pages"]

    def test_the_series_and_its_number(self):
        record = _read(JAMES, series=["Baseball library ; 4"])
        assert (record["series_title"], record["series_volume"]) == (
            "Baseball library",
            "4",
        )
        assert record["series_title_transcribed"] == "Baseball library"

    def test_the_first_language_listed(self):
        languages = [{"key": "/languages/heb"}, {"key": "/languages/eng"}]
        assert _read(ALBOM, languages=languages)["language"] == "heb"
        assert _read(ALBOM, languages=[])["language"] is None

    def test_its_subjects_are_left_out(self):
        assert _edition(JAMES)["subjects"]
        assert _read(JAMES)["subjects"] == []

    def test_the_same_keys_as_a_catalog_record(self):
        catalogs = set(parse_record(marc_record()))
        assert set(read_edition(_book(ALBOM), _edition(ALBOM))) == {
            *catalogs,
            "control_number",
            "year",
            "year_precision",
        }


class TestTheYear:
    @pytest.mark.parametrize(
        "date, year",
        [
            ("1999", (1999, YEAR)),
            ("December 1, 1990", (1990, YEAR)),
            ("Nov 09, 2018", (2018, YEAR)),
            ("c1990", (1990, YEAR)),
            ("1990s", (1990, DECADE)),
            ("[199-?]", (1990, DECADE)),
            ("19--", (1900, CENTURY)),
            # Which of two it files by cannot be told.
            ("1990-1995", (None, YEAR)),
            ("5757 [1996 or 1997]", (None, YEAR)),
            ("", (None, YEAR)),
            (None, (None, YEAR)),
        ],
    )
    def test_a_year_is_read_from_the_date(self, date, year):
        assert publication_year(date) == year


# --- Asking ---

REQUEST = httpx.Request("GET", BOOKS_API)


def _answer(text, status=200):
    return httpx.Response(status, text=text, request=REQUEST)


@pytest.fixture
def requests(monkeypatch):
    """Stand in for every request to Open Library, with no wait between
    them. Each test sets what they answer."""
    get = Mock()
    monkeypatch.setattr(openlibrary.httpx, "get", get)
    monkeypatch.setattr(openlibrary, "REQUEST_DELAY", 0)
    return get


def _has(requests, isbn):
    requests.side_effect = [
        _answer(_saved(f"books-{isbn}.json")),
        _answer(_saved(f"edition-{isbn}.json")),
    ]


class TestLookingUp:
    def test_an_edition_it_has(self, requests):
        _has(requests, JAMES)
        result = look_up(JAMES)
        assert result.success
        (record,) = result.records
        assert record["title"] == (
            "The new Bill James historical baseball abstract"
        )

        books, edition = requests.call_args_list
        assert books.args == (BOOKS_API,)
        assert books.kwargs["params"] == {
            "bibkeys": f"ISBN:{JAMES}",
            "format": "json",
            "jscmd": "data",
        }
        assert edition.args == (
            "https://openlibrary.org/books/OL22378020M.json",
        )
        assert books.kwargs["timeout"] == openlibrary.TIMEOUT

    def test_an_isbn_it_does_not_have(self, requests):
        requests.return_value = _answer(_saved("books-none.json"))
        result = look_up("9780743127127")
        assert (result.success, result.records, result.error) == (
            True,
            [],
            "",
        )
        assert requests.call_count == 1

    @pytest.mark.parametrize(
        "failure, error",
        [
            (httpx.ConnectTimeout("slow"), "No connection within 5s"),
            (httpx.ReadTimeout("slow"), "Request timed out after 30s"),
            (httpx.ConnectError("refused"), "HTTP error: refused"),
        ],
    )
    def test_a_request_that_fails(self, requests, failure, error):
        requests.side_effect = failure
        result = look_up(JAMES)
        assert (result.success, result.records, result.error) == (
            False,
            [],
            error,
        )

    def test_an_edition_with_no_title_is_left_out(self, requests):
        edition = {**_edition(JAMES), "title": "", "subtitle": None}
        requests.side_effect = [
            _answer(_saved(f"books-{JAMES}.json")),
            _answer(json.dumps(edition)),
        ]
        result = look_up(JAMES)
        assert (result.success, result.records) == (True, [])

    def test_an_http_error(self, requests):
        requests.return_value = _answer("Too many requests", status=429)
        result = look_up(JAMES)
        assert not result.success
        assert result.error == "HTTP 429: Too Many Requests"

    def test_an_answer_that_is_not_json(self, requests):
        requests.return_value = _answer("<html>Down for maintenance</html>")
        result = look_up(JAMES)
        assert not result.success
        assert result.error == "The response is not JSON"

    def test_no_answer_for_the_edition_is_no_answer(self, requests):
        requests.side_effect = [
            _answer(_saved(f"books-{JAMES}.json")),
            httpx.ReadTimeout("slow"),
        ]
        result = look_up(JAMES)
        assert not result.success
        assert result.records == []

    def test_an_answer_is_not_asked_for_twice(self, requests):
        _has(requests, JAMES)
        look_up(JAMES)
        again = look_up(JAMES)
        assert requests.call_count == 2
        assert again.records

    def test_a_failure_is_not_kept(self, requests):
        requests.side_effect = [
            httpx.ReadTimeout("slow"),
            _answer(_saved(f"books-{ALBOM}.json")),
            _answer(_saved(f"edition-{ALBOM}.json")),
        ]
        assert not look_up(ALBOM).success
        assert look_up(ALBOM).records

    def test_requests_are_a_second_apart(self, requests, monkeypatch):
        clock = [1_000.0]
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            clock[0] += seconds

        monkeypatch.setattr(openlibrary, "REQUEST_DELAY", 1)
        monkeypatch.setattr(openlibrary, "_next_request", 0.0)
        monkeypatch.setattr(openlibrary.time, "monotonic", lambda: clock[0])
        monkeypatch.setattr(openlibrary.time, "sleep", sleep)
        _has(requests, ALBOM)
        look_up(ALBOM)
        assert slept == [1]


class TestTheUserAgent:
    def test_it_names_the_application(self, requests):
        _has(requests, JAMES)
        with override_settings(OPEN_LIBRARY_CONTACT=""):
            look_up(JAMES)
        for request in requests.call_args_list:
            assert request.kwargs["headers"] == {"User-Agent": "otzar"}

    def test_with_the_contact_open_library_asks_for(self, requests):
        _has(requests, JAMES)
        with override_settings(
            OPEN_LIBRARY_CONTACT="https://example.org/contact"
        ):
            assert user_agent() == "otzar (https://example.org/contact)"
            look_up(JAMES)
        for request in requests.call_args_list:
            assert request.kwargs["headers"] == {
                "User-Agent": "otzar (https://example.org/contact)"
            }


# --- The record it makes ---


@pytest.fixture
def search_index(db):
    ensure_fts_table()


class TestTheRecordItMakes:
    def test_its_columns(self):
        record = as_record(_read(JAMES))
        assert record.title == (
            "The new Bill James historical baseball abstract"
        )
        assert record.statement_of_responsibility == "Bill James"
        assert record.date_of_publication == 2003
        assert record.date_of_publication_precision == Record.YEAR
        assert record.date_of_publication_display == "2003"
        assert record.place_of_publication == "New York"
        assert record.physical_description == "x, 1012 p."
        assert record.language == "eng"
        assert record.source_catalog == "OPENLIB"
        assert record.source_marc is None

    def test_a_decade(self):
        record = as_record(_read(ALBOM, publish_date="199-"))
        assert record.date_of_publication == 1990
        assert record.date_of_publication_precision == Record.DECADE

    def test_its_numbers(self):
        candidate = _read(ALBOM)
        assert control_number(candidate) == ("OPENLIB", "OL8414660M")
        assert identifiers(candidate) == [
            ("ISBN", "9780937247549"),
            ("ISBN", ALBOM),
            ("OPENLIB", "OL8414660M"),
        ]

    def test_added_it_is_credited_to_open_library(self, search_index):
        record = _create_record_from_candidate(_read(JAMES), None)
        assert record.source_line == "Open Library"
        assert record.get_source_catalog_display() == "Open Library"
        assert [a.name for a in record.authors.all()] == ["Bill James"]
        assert [p.name for p in record.publishers.all()] == ["Free Press"]
        assert set(
            ExternalIdentifier.objects.filter(record=record).values_list(
                "identifier_type", "value"
            )
        ) == {
            ("ISBN", JAMES),
            ("OCLC", "52241796"),
            ("LCC", "GV863.A1 J36 2003"),
            ("OPENLIB", "OL22378020M"),
        }
        assert record.subjects.count() == 0


@pytest.mark.django_db
class TestItsCard:
    def test_it_says_it_is_not_a_library_catalog_record(self):
        (card,) = lay_out([_read(ALBOM)]).cards
        assert card.source == "Open Library"
        assert card.source_named == "Open Library"
        assert not card.from_a_catalog
        # It has no MARC and no notes, so nothing more to open.
        assert card.more == ""

    def test_a_catalog_record_beside_it(self):
        catalogs = {**parse_record(marc_record()), "source_catalog": "LC"}
        found = lay_out([_read(ALBOM), catalogs])
        assert [card.from_a_catalog for card in found.cards] == [
            False,
            True,
        ]
        assert (
            sources([_read(ALBOM), catalogs])
            == "Open Library and the Library of Congress"
        )


def _text(response):
    return " ".join(strip_tags(response.content.decode()).split())


class TestItsPages:
    def test_the_card(self, admin_client, db):
        scan_with(_read(ALBOM), isbn=ALBOM)
        page = _text(admin_client.get(reverse("review_queue")))
        assert "Open Library · not a library catalog's record" in page
        assert "1 record from Open Library" in page

    def test_the_record_page(self, admin_client, search_index):
        record = _create_record_from_candidate(_read(JAMES), None)
        page = _text(admin_client.get(record_url(record)))
        assert "Record from Open Library" in page
        assert "MARC" not in page
        assert "Open Library OL22378020M" in page


NOTHING = SRUResult(
    success=True,
    data=(
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
        "<numberOfRecords>0</numberOfRecords></searchRetrieveResponse>"
    ),
)


@pytest.mark.django_db
class TestLookingUpAnISBNNoCatalogHas:
    def test_open_library_gives_a_candidate(
        self, admin_client, requests, open_library_has_nothing, monkeypatch
    ):
        monkeypatch.setattr(
            "sources.cascade.client_for",
            lambda catalog: Mock(search=Mock(return_value=NOTHING)),
        )
        open_library_has_nothing.side_effect = look_up
        _has(requests, JAMES)

        page = _text(
            admin_client.post(reverse("isbn_lookup"), {"isbn": JAMES})
        )
        assert f"1 record for ISBN {JAMES}" in page
        assert "Open Library · not a library catalog's record" in page
        assert "Could not search" not in page
        (candidate,) = ScanResult.objects.get().candidate_records
        assert candidate["source_catalog"] == "OPENLIB"
        assert candidate["control_number"] == "OL22378020M"

    def test_when_it_does_not_answer_the_page_says_so(
        self, admin_client, requests, open_library_has_nothing, monkeypatch
    ):
        monkeypatch.setattr(
            "sources.cascade.client_for",
            lambda catalog: Mock(search=Mock(return_value=NOTHING)),
        )
        open_library_has_nothing.side_effect = look_up
        requests.side_effect = httpx.ConnectTimeout("slow")

        page = _text(
            admin_client.post(reverse("isbn_lookup"), {"isbn": JAMES})
        )
        assert f"No records for ISBN {JAMES}" in page
        assert "Could not search Open Library." in page
        assert ScanResult.objects.get().unanswered == ["OPENLIB"]

    def test_one_not_asked_is_named_as_a_catalog_is(self):
        scan = ScanResult(
            unanswered=["K10PLUS", "OPENLIB"], not_asked=["OPENLIB"]
        )
        assert scan.unanswered_catalogs == (
            "the K10plus union catalog or Open Library (not asked, because "
            "it did not answer in the last five minutes)"
        )
