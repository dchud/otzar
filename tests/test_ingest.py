import io
import json
import os
import re
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils.html import strip_tags

from catalog.models import Author, Record, TitlePageImage
from catalog.results import record_url
from catalog.search import ensure_fts_table, index_record
from ingest.models import HandEntry
from tests.candidates import answers, named, published_by
from tests.scans import confirm_url, scan_with


@pytest.fixture
def user(db):
    return User.objects.create_user(
        username="cataloger", password="testpass123"
    )


@pytest.fixture
def client_logged_in(user):
    c = Client()
    c.force_login(User.objects.get(username="cataloger"))
    return c


@pytest.mark.django_db
class TestManualEntry:
    def test_requires_login(self, client):
        response = client.get("/ingest/new/")
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_form_loads(self, client_logged_in):
        response = client_logged_in.get("/ingest/new/")
        assert response.status_code == 200
        assert b"Enter a record manually" in response.content

    def test_create_record(self, client_logged_in):
        response = client_logged_in.post(
            "/ingest/new/",
            {
                "title": "Test Book",
                "title_romanized": "",
                "subtitle": "",
                "date_of_publication": "2020",
                "date_of_publication_display": "",
                "place_of_publication": "New York",
                "language": "eng",
                "notes": "",
                "people": json.dumps([{"label": "Test Author"}]),
                "publishers": json.dumps([{"label": "Test Publisher"}]),
                "shelves": json.dumps([{"label": "Shelf A"}]),
            },
        )
        assert response.status_code == 302
        record = Record.objects.get(title="Test Book")
        assert record.record_id.startswith("otzar-")
        assert record.created_by.username == "cataloger"
        assert record.authors.count() == 1
        assert record.publishers.count() == 1
        assert record.locations.count() == 1

    def test_create_hebrew_record(self, client_logged_in):
        response = client_logged_in.post(
            "/ingest/new/",
            {
                "title": "משנה תורה",
                "title_romanized": "Mishneh Torah",
                "subtitle": "",
                "date_of_publication": "",
                "date_of_publication_display": "",
                "place_of_publication": "",
                "language": "heb",
                "notes": "",
                "people": json.dumps(
                    [{"label": "רמבם", "romanized": "Maimonides"}]
                ),
            },
        )
        assert response.status_code == 302
        record = Record.objects.get(title="משנה תורה")
        assert record.slug == "mishneh-torah"
        author = record.authors.first()
        assert author.name == "רמבם"
        assert author.name_romanized == "Maimonides"

    def test_create_minimal_record(self, client_logged_in):
        response = client_logged_in.post(
            "/ingest/new/",
            {
                "title": "Minimal",
                "title_romanized": "",
                "subtitle": "",
                "date_of_publication": "",
                "date_of_publication_display": "",
                "place_of_publication": "",
                "language": "",
                "notes": "",
            },
        )
        assert response.status_code == 302
        record = Record.objects.get(title="Minimal")
        assert record.authors.count() == 0

    def test_invalid_form_redisplays(self, client_logged_in):
        response = client_logged_in.post(
            "/ingest/new/",
            {"title": ""},  # title is required
        )
        assert response.status_code == 200
        assert b"correct the errors" in response.content


@pytest.mark.django_db
class TestManualEntrySentTwice:
    """Each empty form adds one record. Sent again -- a second press of
    its button, or Back and send -- it leads to the record it added."""

    BOOK: ClassVar[dict[str, str]] = {"title": "ספר הבדיקה"}

    def token(self, response):
        (token,) = re.findall(
            r'name="entry" value="([^"]+)"', response.content.decode()
        )
        return token

    def empty_form(self, client):
        return self.token(client.get("/ingest/new/"))

    def test_the_form_sent_twice_adds_one_record(self, client_logged_in):
        entry = self.empty_form(client_logged_in)
        first = client_logged_in.post(
            "/ingest/new/", {**self.BOOK, "entry": entry}
        )
        again = client_logged_in.post(
            "/ingest/new/", {**self.BOOK, "entry": entry}
        )

        record = Record.objects.get()
        assert first.url == "/ingest/new/"
        assert again.status_code == 302
        assert again.url == record_url(record)

    def test_each_empty_form_is_another_book(self, client_logged_in):
        """Two copies of a book entered one after the other are two
        records."""
        for _ in range(2):
            entry = self.empty_form(client_logged_in)
            client_logged_in.post(
                "/ingest/new/", {**self.BOOK, "entry": entry}
            )

        assert Record.objects.count() == 2

    def test_the_form_after_an_added_record_is_a_new_one(
        self, client_logged_in
    ):
        entry = self.empty_form(client_logged_in)
        response = client_logged_in.post(
            "/ingest/new/", {**self.BOOK, "entry": entry}, follow=True
        )

        assert self.token(response) != entry

    def test_a_form_sent_with_a_mistake_keeps_its_token(
        self, client_logged_in
    ):
        entry = self.empty_form(client_logged_in)
        refused = client_logged_in.post(
            "/ingest/new/", {"title": "", "entry": entry}
        )
        assert self.token(refused) == entry
        assert not Record.objects.exists()

        for _ in range(2):
            client_logged_in.post(
                "/ingest/new/", {**self.BOOK, "entry": entry}
            )

        assert Record.objects.count() == 1

    def test_a_record_saved_meanwhile_under_the_token_is_the_one(
        self, client_logged_in, user
    ):
        """Of two posts of one form in flight together, the one that
        comes second to the transaction finds the record the first
        saved."""
        entry = self.empty_form(client_logged_in)
        first = Record.objects.create(title="ספר הבדיקה", created_by=user)

        def the_first_saves():
            HandEntry.objects.create(token=entry, record=first)

        with patch(
            "ingest.views.ensure_fts_table", side_effect=the_first_saves
        ):
            again = client_logged_in.post(
                "/ingest/new/", {**self.BOOK, "entry": entry}
            )

        assert list(Record.objects.all()) == [first]
        assert again.url == record_url(first)

    def test_the_edit_form_has_no_token(self, client_logged_in, user):
        record = Record.objects.create(title="A book", created_by=user)
        page = client_logged_in.get(f"/ingest/edit/{record.record_id}/")

        assert 'name="entry"' not in page.content.decode()


@pytest.mark.django_db
class TestEditRecord:
    def test_edit_loads_existing_data(self, client_logged_in, user):
        record = Record.objects.create(title="Original Title", created_by=user)
        response = client_logged_in.get(f"/ingest/edit/{record.record_id}/")
        assert response.status_code == 200
        assert b"Original Title" in response.content
        assert b"Edit record" in response.content

    def test_edit_saves_changes(self, client_logged_in, user):
        record = Record.objects.create(title="Original", created_by=user)
        response = client_logged_in.post(
            f"/ingest/edit/{record.record_id}/",
            {
                "title": "Updated Title",
                "title_romanized": "",
                "subtitle": "",
                "date_of_publication": "",
                "date_of_publication_display": "",
                "place_of_publication": "",
                "language": "",
                "notes": "",
            },
        )
        assert response.status_code == 302
        record.refresh_from_db()
        assert record.title == "Updated Title"


@pytest.mark.django_db
class TestIngestModeNav:
    """Ingest route is a per-item choice, so it belongs on every page.

    The three ways in already existed as cards on /ingest/, but choosing
    one meant navigating back there between items. On a phone it was
    worse than that: base.html hides the whole nav below the sm
    breakpoint, so a phone that landed on a scan page had no way out of
    it at all.
    """

    @pytest.mark.parametrize(
        "url",
        ["/ingest/scan/", "/ingest/scan-title/", "/ingest/new/"],
    )
    def test_every_ingest_page_offers_all_three_routes(
        self, client_logged_in, url
    ):
        response = client_logged_in.get(url)
        body = response.content.decode()

        assert 'id="ingest-mode-nav"' in body
        assert 'href="/ingest/scan/"' in body
        assert 'href="/ingest/scan-title/"' in body
        assert 'href="/ingest/new/"' in body

    @pytest.mark.parametrize(
        "url,label",
        [
            ("/ingest/scan/", "Scan or enter ISBN"),
            ("/ingest/scan-title/", "Title page"),
            ("/ingest/new/", "Enter manually"),
        ],
    )
    def test_current_route_is_marked_current(
        self, client_logged_in, url, label
    ):
        response = client_logged_in.get(url)
        page = response.content.decode()
        # The ingest bar's own marking, not the site navigation's.
        body = page[page.index('id="ingest-mode-nav"') :]

        marker = 'aria-current="page"'
        assert marker in body
        # The marked link is the one for this page, not another.
        segment = body[body.index(marker) : body.index(marker) + 400]
        assert label in strip_tags(f"<a {segment}")

    def test_nav_reaches_phone_mode_title_page(self, client_logged_in):
        """The bar is the phone's only navigation, so it must render
        in the streamlined capture view too."""
        session = client_logged_in.session
        session["phone_scanner"] = True
        session["phone_scan_target"] = "title"
        session.save()

        response = client_logged_in.get("/ingest/scan-title/")
        body = response.content.decode()

        assert b"<span>Take a photo</span>" in response.content
        assert 'id="ingest-mode-nav"' in body
        assert 'href="/ingest/scan/"' in body

    def test_phone_that_authed_for_barcode_gets_phone_title_layout(
        self, client_logged_in
    ):
        """Tapping "Title page" on a phone that scanned the barcode QR
        must not drop it into the desktop layout.

        phone_scan_auth sets both phone_scanner and phone_scan_target,
        but the target only ever meant "where to redirect after auth".
        Keying the layout off it served the desktop QR sidebar to a
        phone the moment the user switched routes.
        """
        session = client_logged_in.session
        session["phone_scanner"] = True
        session["phone_scan_target"] = "isbn"
        session.save()

        response = client_logged_in.get("/ingest/scan-title/")

        assert b"<span>Take a photo</span>" in response.content
        assert b"Use your phone" not in response.content

    def test_desktop_session_still_gets_desktop_layout(self, client_logged_in):
        response = client_logged_in.get("/ingest/scan-title/")
        assert b"Take or choose a photo" in response.content
        assert b"Use your phone" in response.content


@pytest.mark.django_db
class TestCandidateRecordCreation:
    """A record keeps everything its candidate carries."""

    CANDIDATE: ClassVar[dict[str, Any]] = {
        "title": "Biblia Hebraica Stuttgartensia /",
        "title_romanized": "Torah, Nevi'im u-Khetuvim",
        "authors": [named("Elliger, Karl"), named("Rudolph, Wilhelm")],
        "date": "1994-2003",
        "publishers": [
            published_by("Deutsche Bibelgesellschaft", "Stuttgart")
        ],
        "place": "Stuttgart",
        "language": "ger",
        "source_catalog": "NLI",
        "source_marc": {"leader": "00000nam a2200000 a 4500"},
        "subjects": ["Bible. Old Testament -- Criticism"],
        "isbn": "9783438052285",
        "lccn": "75950123",
    }

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_the_record_has_what_the_candidate_had(
        self, _cover, client_logged_in
    ):
        scan = scan_with(self.CANDIDATE)
        client_logged_in.post(confirm_url(scan))

        scan.refresh_from_db()
        record = scan.created_record
        assert record.title == "Biblia Hebraica Stuttgartensia"
        assert record.title_romanized == "Torah, Nevi'im u-Khetuvim"
        # Not a year, and kept as the catalog printed it.
        assert record.get_date_display() == "1994-2003"
        assert record.place_of_publication == "Stuttgart"
        assert record.language == "ger"
        assert record.source_catalog == "NLI"
        assert record.source_marc == self.CANDIDATE["source_marc"]
        assert {a.name for a in record.authors.all()} == {
            "Elliger, Karl",
            "Rudolph, Wilhelm",
        }
        assert [p.name for p in record.publishers.all()] == [
            "Deutsche Bibelgesellschaft"
        ]
        assert [s.heading for s in record.subjects.all()] == [
            "Bible. Old Testament -- Criticism"
        ]
        assert {
            (i.identifier_type, i.value)
            for i in record.external_identifiers.all()
        } == {("ISBN", "9783438052285"), ("LCCN", "75950123")}


@pytest.mark.django_db
class TestScanClosedOnConfirm:
    """Choosing a candidate has to close the scan that produced it.

    Left open, a title page comes back in the Incoming photos pane on
    every poll, and an ISBN stays in the review queue, both already
    cataloged.
    """

    CANDIDATE: ClassVar[dict[str, str]] = {
        "title": "Mishneh Torah",
        "authors": [named("Maimonides")],
        "date": "1862",
        "publishers": [published_by("Romm", "Vilna")],
        "place": "Vilna",
        "source_catalog": "NLI",
    }

    def _title_page(self, **fields):
        return scan_with(
            self.CANDIDATE,
            scan_type="ocr",
            ocr_output={"title": "Mishneh Torah"},
            **fields,
        )

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_confirmed_title_page_leaves_the_poll_pane(
        self, _cover, client_logged_in, user
    ):
        scan = self._title_page(scanned_by=user)
        before = client_logged_in.get("/ingest/scan-title/poll/")
        assert f"title-page-card-{scan.pk}".encode() in before.content

        client_logged_in.post(confirm_url(scan))

        scan.refresh_from_db()
        assert scan.status == "confirmed"
        assert scan.created_record.title == "Mishneh Torah"
        after = client_logged_in.get("/ingest/scan-title/poll/")
        assert f"title-page-card-{scan.pk}".encode() not in after.content

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_another_users_scan_is_confirmed_too(
        self, _cover, client_logged_in, django_user_model
    ):
        other = django_user_model.objects.create_user(
            username="someone-else", password="testpass123"
        )
        scan = self._title_page(scanned_by=other)
        client_logged_in.post(confirm_url(scan))

        scan.refresh_from_db()
        assert scan.status == "confirmed"
        assert scan.created_record is not None


@pytest.mark.django_db
class TestConfirmingOnce:
    """A scan becomes one record, whole, or stays as it was."""

    CANDIDATE: ClassVar[dict[str, Any]] = {
        "title": "Essays",
        "authors": [named("Cohen, David")],
        "subjects": ["Jews"],
        "isbns": [{"value": "9780827609426"}],
        "source_catalog": "LC",
    }

    @pytest.fixture(autouse=True)
    def no_cover(self):
        with patch("ingest.views.fetch_cover", return_value=None):
            yield

    @pytest.mark.parametrize("posted", [{}, {"from": "queue"}])
    def test_a_second_press_goes_where_the_first_one_went(
        self, client_logged_in, posted
    ):
        url = confirm_url(scan_with(self.CANDIDATE))
        first = client_logged_in.post(url, posted)
        second = client_logged_in.post(url, posted)
        assert Record.objects.count() == 1
        assert (second.status_code, second.url) == (302, first.url)

    def test_a_press_that_arrives_while_the_first_is_saving(
        self, client_logged_in
    ):
        """Both have read the scan as open; only one can claim it."""
        from ingest.models import ScanResult
        from ingest.views import _create_record_from_candidate

        scan = scan_with(self.CANDIDATE)
        ensure_fts_table()
        record = _create_record_from_candidate(self.CANDIDATE, None)

        def somebody_else_finishes():
            ScanResult.objects.filter(pk=scan.pk).update(
                status="confirmed", created_record=record
            )

        with patch(
            "ingest.views.ensure_fts_table",
            side_effect=somebody_else_finishes,
        ):
            response = client_logged_in.post(confirm_url(scan))
        assert response.url.startswith(f"/catalog/{record.record_id}/")
        assert Record.objects.count() == 1

    def test_a_discarded_scan_is_not_added(self, client_logged_in):
        scan = scan_with(self.CANDIDATE, status="discarded")
        response = client_logged_in.post(confirm_url(scan))
        assert response.status_code == 409
        assert "has been discarded" in response.content.decode()
        assert not Record.objects.exists()
        scan.refresh_from_db()
        assert scan.status == "discarded"

    def test_a_candidate_no_longer_on_the_scan_is_not_replaced_by_another(
        self, client_logged_in
    ):
        other = {**self.CANDIDATE, "title": "Other essays"}
        scan = scan_with(self.CANDIDATE, other)
        url = confirm_url(scan, 1)
        scan.candidate_records = [self.CANDIDATE]
        scan.save()
        for response in (
            client_logged_in.get(url),
            client_logged_in.post(url),
        ):
            assert response.status_code == 409
            assert "searched again" in response.content.decode()
        assert not Record.objects.exists()

    def test_the_candidate_is_found_wherever_the_list_puts_it(
        self, client_logged_in
    ):
        other = {**self.CANDIDATE, "title": "Other essays"}
        scan = scan_with(self.CANDIDATE, other)
        url = confirm_url(scan, 0)
        scan.candidate_records = [other, self.CANDIDATE]
        scan.save()
        client_logged_in.post(url)
        scan.refresh_from_db()
        assert scan.created_record.title == "Essays"
        assert scan.selected_candidate_index == 1

    def test_a_failure_partway_leaves_nothing_behind(self, client_logged_in):
        client_logged_in.raise_request_exception = False
        scan = scan_with(self.CANDIDATE)
        with patch(
            "ingest.views.index_record", side_effect=RuntimeError("disk full")
        ):
            response = client_logged_in.post(confirm_url(scan))
        assert response.status_code == 500
        assert not Record.objects.exists()
        assert not Author.objects.exists()
        scan.refresh_from_db()
        assert scan.status == "pending"

        client_logged_in.post(confirm_url(scan))
        assert Record.objects.count() == 1

    def test_a_cover_that_cannot_be_fetched_does_not_undo_the_record(
        self, client_logged_in
    ):
        scan = scan_with(self.CANDIDATE)
        with patch(
            "ingest.views.fetch_cover", side_effect=RuntimeError("refused")
        ):
            response = client_logged_in.post(confirm_url(scan))
        assert response.status_code == 302
        scan.refresh_from_db()
        assert scan.created_record == Record.objects.get()

    def test_a_title_in_no_letters_still_has_a_page_to_go_to(
        self, client_logged_in
    ):
        scan = scan_with({"title": "???", "source_catalog": "LC"})
        response = client_logged_in.post(confirm_url(scan))
        assert client_logged_in.get(response.url).status_code == 200


@pytest.mark.django_db
class TestAlreadyInTheCatalog:
    """A candidate says when the catalog already has the book."""

    HELD = "Already in the catalog"

    @staticmethod
    def marc(number):
        return {"leader": "", "fields": [{"001": number}]}

    def held(self, number_type, value):
        record = Record.objects.create(title="The copy we have")
        record.external_identifiers.create(
            identifier_type=number_type, value=value
        )
        return record

    @pytest.mark.parametrize(
        "number_type,value,candidate",
        [
            ("ISBN", "9780827609426", {"isbn": "9780827609426"}),
            ("ISBN", "0827609426", {"isbns": [{"value": "9780827609426"}]}),
            ("ISBN", "9780827609426", {"isbns": [{"value": "0827609426"}]}),
            ("LCCN", "75950123", {"lccn": " 75950123 "}),
            ("OCLC", "12345", {"oclc": "12345"}),
        ],
    )
    def test_by_any_of_its_numbers(
        self, client_logged_in, number_type, value, candidate
    ):
        record = self.held(number_type, value)
        scan_with({"title": "Book", "source_catalog": "LC", **candidate})
        html = client_logged_in.get("/ingest/queue/").content.decode()
        assert self.HELD in html
        assert f"/catalog/{record.record_id}/" in html

    @pytest.mark.parametrize("catalog", ["NLI", "DNB"])
    @patch("ingest.views.fetch_cover", return_value=None)
    def test_by_the_number_its_own_catalog_gives_it(
        self, _cover, client_logged_in, catalog
    ):
        """Books older than ISBNs often have no other."""
        candidate = {
            "title": "Sefer",
            "source_catalog": catalog,
            "source_marc": self.marc("990026819350205171"),
        }
        first, second = scan_with(candidate), scan_with(candidate)
        client_logged_in.post(confirm_url(first))
        assert self.HELD in (
            client_logged_in.get(confirm_url(second)).content.decode()
        )

        client_logged_in.post(confirm_url(second))
        assert Record.objects.count() == 2

    def test_one_catalogs_number_means_nothing_in_another(
        self, client_logged_in
    ):
        self.held("NLI", "123")
        scan_with(
            {
                "title": "Buch",
                "source_catalog": "DNB",
                "source_marc": self.marc("123"),
                "oclc": "123",
            }
        )
        html = client_logged_in.get("/ingest/queue/").content.decode()
        assert self.HELD not in html

    @pytest.mark.parametrize("phone", [True, False])
    @patch("ingest.views.isbn_lookup", return_value=answers({}))
    def test_a_scan_that_found_nothing_elsewhere_still_says_so(
        self, _lookup, client_logged_in, phone
    ):
        self.held("ISBN", "0827609426")
        session = client_logged_in.session
        session["phone_scanner"] = phone
        session.save()
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "978-0-8276-0942-6"}
        )
        assert "The copy we have" in response.content.decode()

    def test_the_shelf_is_shown_with_it(self, client_logged_in):
        from catalog.models import Location

        record = self.held("ISBN", "9780827609426")
        record.locations.add(Location.objects.create(label="Study 2"))
        scan_with({"title": "Book", "isbn": "9780827609426"})
        html = client_logged_in.get("/ingest/queue/").content.decode()
        assert "The copy we have on Study 2" in strip_tags(html)


@pytest.mark.django_db
class TestScanLists:
    def test_the_barcode_page_lists_barcodes_only(
        self, client_logged_in, user
    ):
        scan_with({"title": "From a barcode"}, isbn="1", scanned_by=user)
        scan_with(
            {"title": "From a title page"}, scan_type="ocr", scanned_by=user
        )
        html = client_logged_in.get("/ingest/scan/poll/").content.decode()
        assert "From a barcode" in html
        assert "From a title page" not in html

    @patch("ingest.views.title_search")
    def test_a_corrected_reading_is_kept(self, search, client_logged_in):
        from sources.cascade import CascadeResult

        search.return_value = {"NLI": CascadeResult(), "LC": CascadeResult()}
        scan = scan_with(scan_type="ocr", ocr_output={"title": "Sefor"})
        client_logged_in.post(
            "/ingest/upload-title/",
            {"action": "search", "scan_id": scan.pk, "title": "Sefer"},
        )
        scan.refresh_from_db()
        assert scan.ocr_output["title"] == "Sefer"
        again = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/edit/")
        assert 'value="Sefer"' in again.content.decode()

    @patch("ingest.views.title_search")
    def test_a_photo_already_dealt_with_is_not_searched_again(
        self, search, client_logged_in
    ):
        scan = scan_with(
            {"title": "Kept"}, scan_type="ocr", status="confirmed"
        )
        response = client_logged_in.post(
            "/ingest/upload-title/",
            {"action": "search", "scan_id": scan.pk, "title": "Sefer"},
        )
        assert response.status_code == 409
        search.assert_not_called()
        scan.refresh_from_db()
        assert scan.candidate_records == [{"title": "Kept"}]


@pytest.mark.django_db
class TestCandidatePayloadStaysOnTheServer:
    """The candidate a search finds must not round-trip through the
    browser to be selected.

    It is on the scan already, and a page of results that carried each
    one's MARC would grow with every field the parser learns to read.
    """

    CANDIDATE: ClassVar[dict[str, Any]] = {
        "title": "Biblia Hebraica Stuttgartensia",
        "authors": [named("Elliger, Karl")],
        "date": "1994",
        "source_catalog": "NLI",
        "source_marc": {"leader": "00000nam a2200000 a 4500"},
        "subjects": ["Bible. Old Testament -- Criticism"],
    }

    @patch("ingest.views.isbn_lookup")
    def test_isbn_lookup_result_carries_no_candidate_payload(
        self, mock_lookup, client_logged_in
    ):
        mock_lookup.return_value = answers(
            {
                "NLI": [self.CANDIDATE],
                "LC": [],
            }
        )
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "9783438052285"}
        )

        html = response.content.decode()
        assert "00000nam a2200000 a 4500" not in html
        assert "/ingest/confirm/" in html

    @patch("ingest.views.title_search")
    def test_title_page_search_result_carries_no_candidate_payload(
        self, search, client_logged_in, user
    ):
        from ingest.models import ScanResult
        from sources.cascade import CascadeResult

        scan = ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output={"title": "Biblia Hebraica Stuttgartensia"},
            scanned_by=user,
        )
        search.return_value = {
            "NLI": CascadeResult(records=[self.CANDIDATE]),
            "LC": CascadeResult(records=[]),
        }

        response = client_logged_in.post(
            "/ingest/upload-title/",
            {
                "action": "search",
                "scan_id": str(scan.pk),
                "title": "Biblia Hebraica Stuttgartensia",
            },
        )

        html = response.content.decode()
        assert "00000nam a2200000 a 4500" not in html
        assert f"/ingest/confirm/{scan.pk}/" in html

    @patch("ingest.views.fetch_cover", return_value=None)
    @patch("ingest.views.isbn_lookup")
    def test_the_record_has_the_marc_the_page_left_out(
        self, mock_lookup, _cover, client_logged_in
    ):
        from ingest.models import ScanResult

        mock_lookup.return_value = answers(
            {
                "NLI": [self.CANDIDATE],
                "LC": [],
            }
        )
        client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "9783438052285"}
        )
        scan = ScanResult.objects.get()

        client_logged_in.post(confirm_url(scan))

        record = Record.objects.get(title="Biblia Hebraica Stuttgartensia")
        assert record.source_marc == {"leader": "00000nam a2200000 a 4500"}
        assert record.subjects.filter(
            heading="Bible. Old Testament -- Criticism"
        ).exists()


@pytest.mark.django_db
class TestTitlePageImagePromotion:
    """Confirming an OCR scan must carry its photo onto the record.

    The photograph is what identified this particular copy, so it has
    to move from ScanResult's staging path to a permanent
    TitlePageImage rather than staying a staging artifact that nothing
    ever reads again.
    """

    CANDIDATE: ClassVar[dict[str, str]] = {
        "title": "Mishneh Torah",
        "authors": [named("Maimonides")],
        "date": "1862",
        "publishers": [published_by("Romm", "Vilna")],
        "place": "Vilna",
        "source_catalog": "NLI",
    }

    def _staged_ocr_scan(self, user):
        from ingest.models import ScanResult

        scan = ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output={"title": "Mishneh Torah"},
            candidate_records=[self.CANDIDATE],
            scanned_by=user,
        )
        scan.image.save("photo.jpg", io.BytesIO(b"fake jpeg data"))
        return scan

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_confirm_promotes_the_image(
        self, _cover, client_logged_in, user, tmp_path, settings
    ):
        settings.MEDIA_ROOT = str(tmp_path)
        scan = self._staged_ocr_scan(user)
        staged_path = scan.image.path

        client_logged_in.post(confirm_url(scan))

        scan.refresh_from_db()
        record = scan.created_record
        assert record is not None

        images = TitlePageImage.objects.filter(record=record)
        assert images.count() == 1
        title_page_image = images.get()
        assert title_page_image.staged is False
        assert title_page_image.image.name.startswith("title-pages/")

        # The staged copy is gone and the field is cleared.
        assert not scan.image
        assert not os.path.exists(staged_path)

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_isbn_scan_image_is_left_alone(
        self, _cover, client_logged_in, user, tmp_path, settings
    ):
        """An ISBN scan's image, if it ever has one, is a barcode photo,
        not a title page, and must not become a TitlePageImage."""
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        scan = ScanResult.objects.create(
            scan_type="isbn",
            status="pending",
            candidate_records=[self.CANDIDATE],
            scanned_by=user,
        )
        scan.image.save("barcode.jpg", io.BytesIO(b"fake jpeg data"))

        client_logged_in.post(confirm_url(scan))

        scan.refresh_from_db()
        assert TitlePageImage.objects.count() == 0
        assert scan.image  # left in place

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_no_image_means_no_title_page_row(
        self, _cover, client_logged_in, user
    ):
        scan = scan_with(self.CANDIDATE, scan_type="ocr")
        response = client_logged_in.post(confirm_url(scan))
        assert response.status_code == 302
        assert TitlePageImage.objects.count() == 0

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_write_failure_loses_neither_the_record_nor_the_photo(
        self, _cover, client_logged_in, user, tmp_path, settings
    ):
        """A storage failure while writing the permanent copy must not
        take the staged photo down with it, and must not stop the
        record from being created -- the record already exists by the
        time the promotion runs.
        """
        settings.MEDIA_ROOT = str(tmp_path)
        scan = self._staged_ocr_scan(user)
        staged_path = scan.image.path

        with patch(
            "ingest.photographs.ContentFile", side_effect=OSError("disk full")
        ):
            response = client_logged_in.post(confirm_url(scan))

        assert response.status_code == 302
        assert Record.objects.filter(title="Mishneh Torah").exists()
        assert TitlePageImage.objects.count() == 0

        scan.refresh_from_db()
        assert scan.image  # not cleared; the staged copy is intact
        assert os.path.exists(staged_path)

    def test_a_photograph_moved_meanwhile_is_not_moved_twice(
        self, user, tmp_path, settings
    ):
        """The staging sweep and the request that added the record can
        both reach one scan. One that commits second, finding the scan
        let go of its photograph, keeps nothing."""
        from ingest.models import ScanResult
        from ingest.photographs import move_to_record

        settings.MEDIA_ROOT = str(tmp_path)
        scan = self._staged_ocr_scan(user)
        staged = scan.image.name
        record = Record.objects.create(title="Mishneh Torah")
        # The other run has committed and not yet deleted the file.
        ScanResult.objects.filter(pk=scan.pk).update(image="")

        assert move_to_record(scan, record) is False

        assert not TitlePageImage.objects.exists()
        copies = (tmp_path / "title-pages").rglob("*")
        assert not [path for path in copies if path.is_file()]
        assert (tmp_path / staged).exists()


@pytest.mark.django_db
class TestConfirmOffersExistingAuthors:
    """Confirming a candidate must not quietly split one person in two.

    The same person arrives romanized from one catalog and in Hebrew
    from another, so building the author with the incoming heading alone
    puts two rows in the catalog for one person and files their books
    apart in the author browse.
    """

    LATIN = "Shneur Zalman, of Lyady, 1745-1812"
    HEBREW = "שניאור זלמן, מליאדי, 1745-1812"

    def candidate(self, **overrides):
        candidate = {
            "title": "לקוטי אמרים",
            "title_romanized": "Likute amarim (Tanya) /",
            "authors": [named(self.HEBREW, self.LATIN)],
            "date": "1984",
            "language": "heb",
            "source_catalog": "LC",
        }
        candidate.update(overrides)
        return candidate

    def start_confirm(self, client, candidate):
        self.url = confirm_url(scan_with(candidate))
        return client.get(self.url)

    def test_no_match_stays_silent(self, client_logged_in):
        Author.objects.create(name="Elliger, Karl")
        response = self.start_confirm(client_logged_in, self.candidate())
        assert response.status_code == 200
        assert response.context["author_matches"] == []
        assert b'name="author_choice"' not in response.content

    def test_a_single_strong_match_is_offered_preselected(
        self, client_logged_in
    ):
        existing = Author.objects.create(name=self.HEBREW)
        response = self.start_confirm(client_logged_in, self.candidate())
        assert [a for a, _ in response.context["author_matches"]] == [existing]
        assert response.context["author_match_default"] == existing.pk
        assert b'name="author_choice"' in response.content

    def test_a_romanized_match_is_offered(self, client_logged_in):
        existing = Author.objects.create(
            name="שניאור זלמן, מלאדי", name_romanized=self.LATIN
        )
        response = self.start_confirm(client_logged_in, self.candidate())
        assert response.context["author_matches"] == [(existing, "romanized")]

    def test_a_variant_match_is_offered_but_not_preselected(
        self, client_logged_in
    ):
        """A variant hit is a suggestion, not a decision."""
        existing = Author.objects.create(
            name=self.LATIN, variant_names=[self.HEBREW]
        )
        candidate = self.candidate(authors=[named(self.HEBREW)])
        response = self.start_confirm(client_logged_in, candidate)
        assert response.context["author_matches"] == [(existing, "variant")]
        assert response.context["author_match_default"] is None

    def test_several_matches_are_offered_without_a_default(
        self, client_logged_in
    ):
        Author.objects.create(name=self.HEBREW)
        Author.objects.create(name="Zalman, Shneur", name_romanized=self.LATIN)
        response = self.start_confirm(client_logged_in, self.candidate())
        assert len(response.context["author_matches"]) == 2
        assert response.context["author_match_default"] is None

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_choosing_an_existing_author_attaches_it(
        self, _cover, client_logged_in
    ):
        """The point of the whole exercise: one row, not two."""
        existing = Author.objects.create(
            name=self.LATIN, variant_names=[self.HEBREW]
        )
        candidate = self.candidate(authors=[named(self.HEBREW)])
        self.start_confirm(client_logged_in, candidate)

        response = client_logged_in.post(
            self.url, {"author_choice": str(existing.pk)}
        )

        assert response.status_code == 302
        record = Record.objects.get(title="לקוטי אמרים")
        assert list(record.authors.all()) == [existing]
        assert Author.objects.count() == 1

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_asking_for_a_new_author_still_creates_one(
        self, _cover, client_logged_in
    ):
        existing = Author.objects.create(name=self.HEBREW)
        self.start_confirm(client_logged_in, self.candidate())

        client_logged_in.post(self.url, {"author_choice": "new"})

        record = Record.objects.get(title="לקוטי אמרים")
        assert record.authors.first() != existing
        assert Author.objects.count() == 2

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_new_author_can_share_a_name_with_another(
        self, _cover, client_logged_in
    ):
        first = Author.objects.create(name="Cohen, David")
        candidate = self.candidate(authors=[named("Cohen, David")])
        self.start_confirm(client_logged_in, candidate)
        client_logged_in.post(self.url, {"author_choice": "new"})
        second = Record.objects.get().authors.get()
        assert (second.name, second != first) == ("Cohen, David", True)

        # With two of them, a confirm that says nothing takes the one
        # entered first rather than failing or adding a third.
        scan = scan_with({**candidate, "title": "Later"})
        client_logged_in.post(confirm_url(scan))
        assert Record.objects.get(title="Later").authors.get() == first

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_romanized_name_finds_the_authors_earlier_books(
        self, _cover, client_logged_in
    ):
        author = Author.objects.create(name=self.HEBREW)
        earlier = Record.objects.create(title="תורה אור")
        earlier.authors.add(author)
        ensure_fts_table()
        index_record(earlier)

        self.start_confirm(client_logged_in, self.candidate())
        client_logged_in.post(self.url, {"author_choice": str(author.pk)})

        found = client_logged_in.get("/search/", {"q": "Shneur Zalman"})
        assert "תורה אור" in found.content.decode()

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_the_queue_confirm_takes_a_single_strong_match(
        self, _cover, client_logged_in, user
    ):
        """The inline confirm has no page to ask on, so it takes the match."""
        existing = Author.objects.create(name=self.HEBREW)
        scan = scan_with(self.candidate(), scanned_by=user)
        client_logged_in.post(confirm_url(scan))

        scan.refresh_from_db()
        assert list(scan.created_record.authors.all()) == [existing]
        assert Author.objects.count() == 1


@pytest.mark.django_db
class TestTitleStatementSurvivesConfirm:
    """The rest of the 245 has to reach the record it describes.

    A candidate card shows the part designation (245 $n), the part title
    (245 $p) and the statement of responsibility (245 $c). Confirming
    the candidate built a Record without them, so what the cataloger
    read on the card was gone from the record a moment later.

    The stored values carry no transcribed punctuation. The record page
    supplies its own ISBD colon between the part number and the part
    title, so a comma or a slash left on the end would print twice over.
    """

    STATEMENT = (
        "translated, annotated, and elucidated by Yisrael Isser Zvi Herczeg."
    )

    CANDIDATE: ClassVar[dict[str, str]] = {
        "title": "Rashi : the Torah, with Rashi's commentary /",
        "volume_part_number": "Volume 2,",
        "volume_part_title": "Sefer Mishpatim /",
        "statement_of_responsibility": STATEMENT,
        "authors": [named("Rashi")],
        "date": "1999",
        "source_catalog": "LC",
    }

    PLAIN_CANDIDATE: ClassVar[dict[str, str]] = {
        "title": "Halakhic man /",
        "authors": [named("Soloveitchik, Joseph Dov")],
        "date": "2007",
        "source_catalog": "NLI",
    }

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_confirm_keeps_all_three(self, _cover, client_logged_in):
        client_logged_in.post(confirm_url(scan_with(self.CANDIDATE)))

        record = Record.objects.get(title__startswith="Rashi")
        assert record.volume_part_number == "Volume 2"
        assert record.volume_part_title == "Sefer Mishpatim"
        assert record.statement_of_responsibility == (
            "translated, annotated, and elucidated by "
            "Yisrael Isser Zvi Herczeg"
        )

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_candidate_carrying_none_of_them_stores_blanks(
        self, _cover, client_logged_in
    ):
        """The fields are blank-not-null, so absence has to read as ''."""
        client_logged_in.post(confirm_url(scan_with(self.PLAIN_CANDIDATE)))

        record = Record.objects.get(title__startswith="Halakhic")
        assert record.volume_part_number == ""
        assert record.volume_part_title == ""
        assert record.statement_of_responsibility == ""


@pytest.mark.django_db
class TestSeriesOnConfirm:
    """Confirming a candidate has to place it in its series.

    The parser reads 490/830 into ``series_title`` and ``series_volume``
    and the card shows both, but nothing wrote them, so a set catalogued
    one volume at a time never became a set.

    A series is identified by its normalized title, because that is the
    only thing every volume of a set agrees on. The volume designation
    is normalized to Arabic digits, so "v. 1" and "חלק א" name the same
    position.

    A series statement is only half a set. Whether the title names a
    work somebody completes or a publisher's line decides whether the
    record gets a position at all, so the candidates below come in both
    shapes: one whose uniform title repeats its series statement, and
    one that is a label on unrelated books.
    """

    @staticmethod
    def candidate(title, series_title, series_volume, **overrides):
        candidate = {
            "title": title,
            "authors": [named("Rashi")],
            "date": "1999",
            "source_catalog": "LC",
            "series_title": series_title,
            "series_volume": series_volume,
        }
        candidate.update(overrides)
        return candidate

    @classmethod
    def work_volume(cls, title, part, series_volume, series_title=None):
        """A candidate whose 130 names the work its series statement does."""
        return cls.candidate(
            title,
            series_title or "Talmud Bavli.",
            series_volume,
            uniform_title={
                "work": "Talmud Bavli",
                "part_name": part,
                "source": "130",
            },
        )

    @staticmethod
    def confirm(client, candidate):
        client.post(confirm_url(scan_with(candidate)))
        return Record.objects.order_by("-id").first()

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_first_confirm_creates_the_series_and_the_volume(
        self, _cover, client_logged_in
    ):
        from catalog.models import Series, SeriesVolume

        record = self.confirm(
            client_logged_in,
            self.work_volume("Pesahim /", "Pesahim", "v. 1"),
        )

        series = Series.objects.get()
        assert series.title == "Talmud Bavli"
        assert series.kind == Series.KIND_WORK

        volume = SeriesVolume.objects.get()
        assert volume.series == series
        assert volume.record == record
        assert volume.volume_number == "1"
        assert volume.held is True

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_second_volume_joins_the_series_the_first_made(
        self, _cover, client_logged_in
    ):
        """The same set catalogued twice is one series, not two.

        The two records come from catalogs that punctuate the series
        statement differently and write the volume number differently.
        Neither difference is about the set, so neither may split it.
        """
        from catalog.models import Series, SeriesVolume

        first = self.confirm(
            client_logged_in,
            self.work_volume("Pesahim /", "Pesahim", "v. 1"),
        )
        second = self.confirm(
            client_logged_in,
            self.work_volume(
                "Sukkah /", "Sukkah", "vol. II", series_title="Talmud bavli ;"
            ),
        )

        assert Series.objects.count() == 1
        series = Series.objects.get()
        assert SeriesVolume.objects.filter(series=series).count() == 2
        assert sorted(v.volume_number for v in series.volumes.all()) == [
            "1",
            "2",
        ]
        assert series.volumes.get(volume_number="1").record == first
        assert series.volumes.get(volume_number="2").record == second

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_confirm_claims_a_gap_left_for_the_volume(
        self, _cover, client_logged_in
    ):
        """A placeholder for a volume not yet held is filled, not doubled."""
        from catalog.models import Series, SeriesVolume
        from ingest.series_workflow import create_series_volumes

        series = Series.objects.create(
            title="Talmud Bavli", kind=Series.KIND_WORK
        )
        create_series_volumes(series, "1-3")

        record = self.confirm(
            client_logged_in,
            self.work_volume("Betsah /", "Betsah", "v. 3"),
        )

        assert SeriesVolume.objects.count() == 3
        volume = series.volumes.get(volume_number="3")
        assert volume.record == record
        assert volume.held is True

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_candidate_with_no_series_confirms_cleanly(
        self, _cover, client_logged_in
    ):
        from catalog.models import Series, SeriesVolume

        record = self.confirm(
            client_logged_in,
            {
                "title": "Halakhic man /",
                "authors": [named("Soloveitchik, Joseph Dov")],
                "date": "2007",
                "source_catalog": "NLI",
                "series_title": None,
                "series_volume": None,
            },
        )

        assert record is not None
        assert Series.objects.count() == 0
        assert SeriesVolume.objects.count() == 0

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_publishers_series_gets_no_volume_positions(
        self, _cover, client_logged_in
    ):
        """ArtScroll names no work, so the record joins it unnumbered."""
        from catalog.models import Series, SeriesVolume

        record = self.confirm(
            client_logged_in,
            self.candidate("Bereshit /", "ArtScroll series ;", ""),
        )

        series = Series.objects.get()
        assert series.title == "ArtScroll series"
        assert series.kind == Series.KIND_IMPRINT
        assert list(record.series.all()) == [series]
        assert SeriesVolume.objects.count() == 0

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_two_books_under_one_imprint_are_not_volumes_of_each_other(
        self, _cover, client_logged_in
    ):
        """Neither displaces the other, and neither is numbered."""
        from catalog.models import Series, SeriesVolume

        first = self.confirm(
            client_logged_in,
            self.candidate("Bereshit /", "ArtScroll series ;", ""),
        )
        second = self.confirm(
            client_logged_in,
            self.candidate("Shemot /", "Artscroll Series.", ""),
        )

        series = Series.objects.get()
        assert set(series.records.all()) == {first, second}
        assert SeriesVolume.objects.count() == 0

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_a_persons_classification_survives_a_disagreeing_record(
        self, _cover, client_logged_in
    ):
        """Copy cataloging is evidence about a set, not a vote on it."""
        from catalog.models import Series, SeriesVolume

        series = Series.objects.create(
            title="Talmud Bavli",
            kind=Series.KIND_IMPRINT,
            kind_source=Series.SOURCE_ASSERTED,
        )

        self.confirm(
            client_logged_in,
            self.work_volume("Pesahim /", "Pesahim", "v. 1"),
        )

        series.refresh_from_db()
        assert series.kind == Series.KIND_IMPRINT
        assert SeriesVolume.objects.count() == 0


@pytest.mark.django_db
class TestLinkRecordToSeries:
    """The helper both confirm paths run through.

    The kind argument is what the incoming record's evidence says. These
    exercise the work-set path, where a record takes a position; the
    publisher's-series path is covered where the classification is.
    """

    @pytest.fixture
    def record(self, user):
        return Record.objects.create(title="Bereshit", created_by=user)

    def test_linking_twice_leaves_one_volume(self, record):
        from catalog.models import Series, SeriesVolume
        from ingest.series_workflow import link_record_to_series

        first = link_record_to_series(
            record, "Talmud Bavli ;", "v. 1", Series.KIND_WORK
        )
        second = link_record_to_series(
            record, "Talmud Bavli ;", "v. 1", Series.KIND_WORK
        )

        assert first == second
        assert SeriesVolume.objects.count() == 1

    def test_a_record_offered_a_second_number_keeps_its_place(self, record):
        """One record holds one position in a series, not two."""
        from catalog.models import Series, SeriesVolume
        from ingest.series_workflow import link_record_to_series

        link_record_to_series(record, "Talmud Bavli", "v. 1", Series.KIND_WORK)
        link_record_to_series(record, "Talmud Bavli", "v. 2", Series.KIND_WORK)

        assert SeriesVolume.objects.filter(record=record).count() == 1

    def test_no_title_links_nothing(self, record):
        from catalog.models import Series, SeriesVolume
        from ingest.series_workflow import link_record_to_series

        assert link_record_to_series(record, "", "v. 1") is None
        assert link_record_to_series(record, None, "") is None
        assert Series.objects.count() == 0
        assert SeriesVolume.objects.count() == 0

    @pytest.mark.parametrize("volume", ["", None, "Introduction"])
    def test_unnumbered_volumes_all_join_the_set_and_take_no_place(
        self, record, user, volume
    ):
        """A 490 with no $v is common, and so is a set of twelve of them."""
        from catalog.models import Series, SeriesVolume
        from ingest.series_workflow import link_record_to_series

        other = Record.objects.create(title="Shemot", created_by=user)
        for each in (record, other):
            assert (
                link_record_to_series(
                    each, "Mishneh Torah", volume, Series.KIND_WORK
                )
                is None
            )

        assert SeriesVolume.objects.count() == 0
        assert set(Series.objects.get().unnumbered()) == {record, other}

    def test_a_volume_whose_number_is_learned_later_takes_its_place(
        self, record
    ):
        from catalog.models import Series
        from ingest.series_workflow import link_record_to_series

        link_record_to_series(record, "Mishneh Torah", "", Series.KIND_WORK)
        volume = link_record_to_series(
            record, "Mishneh Torah", "v. 2", Series.KIND_WORK
        )

        assert volume.volume_number == "2"
        assert list(Series.objects.get().unnumbered()) == []

    def test_two_spellings_of_one_number_are_one_position(self, record, user):
        """Gematria and a Roman numeral for three are the same volume."""
        from catalog.models import Series, SeriesVolume
        from ingest.series_workflow import link_record_to_series

        other = Record.objects.create(title="Shemot", created_by=user)
        link_record_to_series(
            record, "Mishneh Torah", "vol. III", Series.KIND_WORK
        )

        assert (
            link_record_to_series(
                other, "Mishneh Torah", "חלק ג", Series.KIND_WORK
            )
            is None
        )
        assert SeriesVolume.objects.count() == 1
        assert SeriesVolume.objects.get().volume_number == "3"
        assert list(Series.objects.get().unnumbered()) == [other]
