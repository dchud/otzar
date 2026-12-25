from datetime import timedelta
from difflib import SequenceMatcher
from typing import ClassVar
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone
from django.utils.html import strip_tags

from ingest.models import ScanResult
from ingest.views import LONG_PENDING_DAYS, _is_long_pending
from tests.candidates import answers, named, published_by
from tests.scans import confirm_url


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


@pytest.fixture
def pending_isbn_scan(user):
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="978-0-13-110362-7",
        candidate_records=[
            {
                "title": "The C Programming Language",
                "authors": [named("Kernighan, Brian W.")],
                "date": "1988",
                "publishers": [
                    published_by("Prentice Hall", "Englewood Cliffs, N.J.")
                ],
                "place": "Englewood Cliffs, N.J.",
                "language": "eng",
                "source_catalog": "LC",
            },
            {
                "title": "The C Programming Language (2nd ed.)",
                "authors": [named("Kernighan, Brian W.")],
                "date": "1988",
                "source_catalog": "NLI",
            },
        ],
        scanned_by=user,
    )


@pytest.fixture
def pending_ocr_scan(user):
    return ScanResult.objects.create(
        scan_type="ocr",
        ocr_output={"title": "Sample Book", "author": "Author Name"},
        candidate_records=[
            {
                "title": "Sample Book",
                "authors": [named("Author Name")],
                "date": "2020",
                "source_catalog": "NLI",
            }
        ],
        scanned_by=user,
    )


@pytest.fixture
def rich_scan(user):
    """A scan whose candidate fills every column the row can show."""
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="978-3-438-05228-5",
        candidate_records=[
            {
                "title": "Biblia Hebraica Stuttgartensia",
                "title_romanized": "Torah, Neviim u-Khetuvim",
                "authors": [named("Elliger, Karl"), named("Rudolph, Wilhelm")],
                "date": "1994-2003",
                "publishers": [
                    published_by("Deutsche Bibelgesellschaft", "Stuttgart")
                ],
                "place": "Stuttgart",
                "language": "ger",
                "series_title": "Biblia Hebraica",
                "series_volume": "4",
                "subjects": ["Bible. Old Testament -- Criticism"],
                "isbn": "9783438052285",
                "lccn": "75950123",
                "oclc": "12345678",
                "lc_classification": "BS715 1994",
                "dewey_classification": "221.44",
                "source_catalog": "NLI",
            }
        ],
        scanned_by=user,
    )


@pytest.fixture
def empty_isbn_scan(user):
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9780000000002",
        candidate_records=[],
        scanned_by=user,
    )


@pytest.fixture
def empty_ocr_scan(user):
    return ScanResult.objects.create(
        scan_type="ocr",
        ocr_output={
            "title": "Sefer ha-Zohar",
            "subtitle": "",
            "publisher": "Romm",
            "place": "Vilna",
            "date": "1882",
            "title_romanized": "Sefer ha-Zohar",
            "author": "",
            "author_romanized": "",
        },
        candidate_records=[],
        scanned_by=user,
    )


@pytest.mark.django_db
class TestReviewQueue:
    def test_requires_login(self, client):
        response = client.get("/ingest/queue/")
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_page_loads(self, client_logged_in):
        response = client_logged_in.get("/ingest/queue/")
        assert response.status_code == 200
        assert b"Review queue" in response.content

    def test_shows_pending_scans(self, client_logged_in, pending_isbn_scan):
        response = client_logged_in.get("/ingest/queue/")
        assert response.status_code == 200
        assert b"978-0-13-110362-7" in response.content

    def test_shows_ocr_scan(self, client_logged_in, pending_ocr_scan):
        response = client_logged_in.get("/ingest/queue/")
        assert response.status_code == 200
        assert b"Sample Book" in response.content

    def test_shows_scans_made_by_other_users(self, db, pending_isbn_scan):
        """Several people scan while one reviews; the reviewer needs
        the whole queue, not just what they scanned themselves."""
        User.objects.create_user(username="other", password="testpass123")
        c = Client()
        c.force_login(User.objects.get(username="other"))
        response = c.get("/ingest/queue/")
        assert response.status_code == 200
        assert b"978-0-13-110362-7" in response.content

    def test_ingest_root_renders_the_same_queue(
        self, client_logged_in, pending_isbn_scan
    ):
        response = client_logged_in.get("/ingest/")
        assert response.status_code == 200
        assert b"Review queue" in response.content
        assert b"978-0-13-110362-7" in response.content


@pytest.mark.django_db
class TestQueueCountInNav:
    """The mode bar's Queue item carries the count of pending scans.

    The count lives on every ingest page, not only on the queue itself,
    so a cataloger standing on the scan page right after scanning can
    tell whether it landed without navigating away to look.
    """

    def test_zero_when_nothing_is_pending(self, client_logged_in):
        response = client_logged_in.get("/ingest/scan/")
        assert response.status_code == 200
        assert b">0</span>" in response.content

    def test_tracks_what_is_actually_pending(
        self, client_logged_in, pending_isbn_scan, pending_ocr_scan
    ):
        response = client_logged_in.get("/ingest/scan/")
        assert b">2</span>" in response.content

    def test_is_not_scoped_to_the_current_user(self, db, pending_isbn_scan):
        """Matches the queue itself: the count is everyone's pending
        scans, not just the current user's."""
        User.objects.create_user(username="other", password="testpass123")
        c = Client()
        c.force_login(User.objects.get(username="other"))
        response = c.get("/ingest/scan/")
        assert b">1</span>" in response.content


@pytest.mark.django_db
class TestConfirmScan:
    def test_confirm_creates_record(self, client_logged_in, pending_isbn_scan):
        response = client_logged_in.post(
            confirm_url(pending_isbn_scan), {"from": "queue"}
        )
        assert (response.status_code, response.url) == (302, "/ingest/queue/")

        pending_isbn_scan.refresh_from_db()
        assert pending_isbn_scan.status == "confirmed"
        assert pending_isbn_scan.selected_candidate_index == 0
        assert pending_isbn_scan.created_record is not None

        record = pending_isbn_scan.created_record
        assert record.title == "The C Programming Language"
        assert record.authors.filter(name="Kernighan, Brian W.").exists()

    def test_confirm_second_candidate(
        self, client_logged_in, pending_isbn_scan
    ):
        response = client_logged_in.post(
            confirm_url(pending_isbn_scan, 1), {"from": "scan"}
        )
        assert (response.status_code, response.url) == (302, "/ingest/scan/")

        pending_isbn_scan.refresh_from_db()
        assert pending_isbn_scan.selected_candidate_index == 1
        record = pending_isbn_scan.created_record
        assert "2nd ed." in record.title

    def test_looking_at_a_candidate_adds_nothing(
        self, client_logged_in, pending_isbn_scan
    ):
        response = client_logged_in.get(confirm_url(pending_isbn_scan))
        assert response.status_code == 200
        pending_isbn_scan.refresh_from_db()
        assert pending_isbn_scan.status == "pending"

    def test_confirm_returns_to_the_queue_as_it_was_narrowed(
        self, client_logged_in, pending_isbn_scan
    ):
        response = client_logged_in.post(
            confirm_url(pending_isbn_scan), {"from": "old"}
        )
        assert response.url == "/ingest/queue/?age=old"


@pytest.mark.django_db
class TestDiscardScan:
    def test_discard_marks_as_discarded(
        self, client_logged_in, pending_isbn_scan
    ):
        response = client_logged_in.post(
            f"/ingest/discard/{pending_isbn_scan.pk}/"
        )
        assert response.status_code == 302

        pending_isbn_scan.refresh_from_db()
        assert pending_isbn_scan.status == "discarded"

    def test_an_added_scan_cannot_be_discarded(
        self, client_logged_in, pending_isbn_scan
    ):
        ScanResult.objects.update(status="confirmed")
        for url in (
            f"/ingest/discard/{pending_isbn_scan.pk}/",
            f"/ingest/scan-title/{pending_isbn_scan.pk}/discard/",
        ):
            client_logged_in.post(url)
            pending_isbn_scan.refresh_from_db()
            assert pending_isbn_scan.status == "confirmed"

    def test_discard_requires_post(self, client_logged_in, pending_isbn_scan):
        response = client_logged_in.get(
            f"/ingest/discard/{pending_isbn_scan.pk}/"
        )
        assert response.status_code == 405


def _queue_html(client):
    response = client.get("/ingest/queue/")
    assert response.status_code == 200
    return response.content.decode()


def _queue_text(client):
    """The queue as it reads, without its markup."""
    return " ".join(strip_tags(_queue_html(client)).split())


@pytest.mark.django_db
class TestQueueRows:
    """A scan's row says what was found, and opens to the records, each
    with what a cataloger needs to judge a match."""

    def test_the_row_says_what_was_found_and_who_scanned_it(
        self, client_logged_in, rich_scan
    ):
        text = _queue_text(client_logged_in)
        assert (
            "Biblia Hebraica Stuttgartensia 1 record from the National "
            "Library of Israel ISBN 978-3-438-05228-5 · cataloger, "
        ) in text

    def test_the_newest_is_open(
        self, client_logged_in, pending_isbn_scan, rich_scan
    ):
        page = client_logged_in.get("/ingest/queue/")
        assert [(s.pk, s.is_open) for s in page.context["scans"]] == [
            (rich_scan.pk, True),
            (pending_isbn_scan.pk, False),
        ]

    def test_the_one_asked_for_is_open(
        self, client_logged_in, pending_isbn_scan, rich_scan
    ):
        page = client_logged_in.get(
            "/ingest/queue/", {"open": pending_isbn_scan.pk}
        )
        assert [s.pk for s in page.context["scans"] if s.is_open] == [
            pending_isbn_scan.pk
        ]

    @pytest.mark.parametrize("opened", ["", "x", "999999"])
    def test_the_newest_is_open_when_the_one_asked_for_is_gone(
        self, client_logged_in, rich_scan, opened
    ):
        page = client_logged_in.get("/ingest/queue/", {"open": opened})
        assert page.context["scans"][0].is_open

    def test_row_names_title_and_author(self, client_logged_in, rich_scan):
        html = _queue_html(client_logged_in)
        assert "Biblia Hebraica Stuttgartensia" in html
        assert "Elliger, Karl" in html

    def test_row_shows_date_publisher_and_place(
        self, client_logged_in, rich_scan
    ):
        html = _queue_html(client_logged_in)
        assert "1994-2003" in html
        assert "Deutsche Bibelgesellschaft" in html
        assert "Stuttgart" in html

    def test_row_shows_series_and_volume(self, client_logged_in, rich_scan):
        assert "(Biblia Hebraica ; 4)" in _queue_text(client_logged_in)

    def test_row_shows_identifiers_and_source(
        self, client_logged_in, rich_scan
    ):
        text = _queue_text(client_logged_in)
        assert "ISBN 9783438052285" in text
        assert "LCCN 75950123" in text
        assert "OCLC 12345678" in text
        assert "National Library of Israel" in text


@pytest.mark.django_db
class TestCards:
    """A card carries the field set the record would receive."""

    def test_a_card_lists_every_author(self, client_logged_in, rich_scan):
        assert "Rudolph, Wilhelm" in _queue_html(client_logged_in)

    def test_a_card_lists_subjects(self, client_logged_in, rich_scan):
        html = _queue_html(client_logged_in)
        assert "Bible. Old Testament -- Criticism" in html

    def test_a_card_names_the_language(self, client_logged_in, rich_scan):
        assert "German" in _queue_html(client_logged_in)

    def test_a_card_shows_every_identifier(self, client_logged_in, rich_scan):
        html = _queue_html(client_logged_in)
        assert "BS715 1994" in html
        assert "221.44" in html

    def test_a_card_opens_the_page_that_adds_it(
        self, client_logged_in, rich_scan
    ):
        assert f'href="{confirm_url(rich_scan)}?from=queue"' in _queue_html(
            client_logged_in
        )
        page = client_logged_in.get(confirm_url(rich_scan))
        assert b"Biblia Hebraica Stuttgartensia" in page.content
        assert b"Rudolph, Wilhelm" in page.content


@pytest.mark.django_db
class TestZeroCandidateScans:
    """A scan that matched nothing says so where the user is looking."""

    def test_says_so_at_the_top_level(self, client_logged_in, empty_isbn_scan):
        assert "No records found" in _queue_text(client_logged_in)

    def test_shows_no_card(self, client_logged_in, empty_isbn_scan):
        assert "Use this record" not in _queue_html(client_logged_in)

    def test_isbn_scan_offers_the_search_again(
        self, client_logged_in, empty_isbn_scan
    ):
        html = _queue_html(client_logged_in)
        assert 'hx-post="/ingest/isbn-lookup/"' in html
        assert 'name="isbn" value="9780000000002"' in html
        assert "Search again" in html

    def test_ocr_scan_offers_the_search_again(
        self, client_logged_in, empty_ocr_scan
    ):
        html = _queue_html(client_logged_in)
        assert 'hx-post="/ingest/upload-title/"' in html
        assert 'name="action" value="search"' in html
        assert f'name="scan_id" value="{empty_ocr_scan.pk}"' in html
        assert 'name="title" value="Sefer ha-Zohar"' in html
        assert 'name="place" value="Vilna"' in html

    def test_offers_discard(self, client_logged_in, empty_isbn_scan):
        html = _queue_html(client_logged_in)
        assert f'action="/ingest/discard/{empty_isbn_scan.pk}/"' in html


@pytest.mark.django_db
class TestRepeatIsbnSearch:
    """Searching again from the queue updates the scan already there.

    Without this the queue grows a second pending row for the same
    book every time the user retries, and the first one stays behind
    with its empty candidate list.
    """

    RESULT: ClassVar[dict[str, list[dict[str, str]]]] = {
        "NLI": [{"title": "Found on the second pass"}],
        "LC": [],
    }

    @patch("ingest.views.isbn_lookup")
    def test_reuses_the_scan_it_was_launched_from(
        self, mock_lookup, client_logged_in, empty_isbn_scan
    ):
        mock_lookup.return_value = answers(self.RESULT)
        before = ScanResult.objects.count()

        response = client_logged_in.post(
            "/ingest/isbn-lookup/",
            {
                "isbn": empty_isbn_scan.isbn,
                "scan_id": str(empty_isbn_scan.pk),
            },
        )
        assert response.status_code == 200
        assert ScanResult.objects.count() == before

        empty_isbn_scan.refresh_from_db()
        assert (
            empty_isbn_scan.candidate_records[0]["title"]
            == "Found on the second pass"
        )

    @patch("ingest.views.isbn_lookup")
    def test_shows_the_row_again_with_what_was_found(
        self, mock_lookup, client_logged_in, empty_isbn_scan
    ):
        mock_lookup.return_value = answers(self.RESULT)
        response = client_logged_in.post(
            "/ingest/isbn-lookup/",
            {
                "isbn": empty_isbn_scan.isbn,
                "scan_id": str(empty_isbn_scan.pk),
                "from": "old",
            },
        )
        html = response.content.decode()
        assert f'id="scan-{empty_isbn_scan.pk}"' in html
        assert "<details open>" in html
        assert "?from=old" in html

    @patch("ingest.views.isbn_lookup")
    def test_lookup_without_a_scan_still_creates_one(
        self, mock_lookup, client_logged_in
    ):
        mock_lookup.return_value = answers(self.RESULT)
        before = ScanResult.objects.count()

        client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "9780000000002"}
        )

        assert ScanResult.objects.count() == before + 1

    @patch("ingest.views.isbn_lookup")
    def test_reuses_another_users_scan_from_the_queue(
        self, mock_lookup, client_logged_in, db
    ):
        """Searching again from someone else's queue row updates that
        row rather than leaving it behind with an empty candidate list
        while a duplicate accumulates elsewhere."""
        mock_lookup.return_value = answers(self.RESULT)
        other = User.objects.create_user(
            username="stranger", password="testpass123"
        )
        theirs = ScanResult.objects.create(
            scan_type="isbn",
            isbn="9780000000002",
            candidate_records=[],
            scanned_by=other,
        )
        before = ScanResult.objects.count()

        client_logged_in.post(
            "/ingest/isbn-lookup/",
            {"isbn": theirs.isbn, "scan_id": str(theirs.pk)},
        )

        assert ScanResult.objects.count() == before
        theirs.refresh_from_db()
        assert theirs.candidate_records[0]["title"] == (
            "Found on the second pass"
        )


def _backdated_scan(user, days, isbn="9780000000001"):
    scan = ScanResult.objects.create(
        scan_type="isbn",
        isbn=isbn,
        candidate_records=[],
        scanned_by=user,
    )
    ScanResult.objects.filter(pk=scan.pk).update(
        created_at=timezone.now() - timedelta(days=days)
    )
    scan.refresh_from_db()
    return scan


@pytest.mark.django_db
class TestLongPendingClassification:
    """A scan nobody finishes stays in the queue forever by design --
    this is what tells "kept forever" apart from "kept and forgotten."
    """

    def test_a_scan_just_under_the_threshold_is_not_long_pending(self, user):
        scan = _backdated_scan(user, LONG_PENDING_DAYS - 1)
        assert _is_long_pending(scan) is False

    def test_a_scan_just_over_the_threshold_is_long_pending(self, user):
        scan = _backdated_scan(user, LONG_PENDING_DAYS + 1)
        assert _is_long_pending(scan) is True

    def test_a_brand_new_scan_is_not_long_pending(self, user):
        scan = ScanResult.objects.create(
            scan_type="isbn",
            isbn="9780000000001",
            candidate_records=[],
            scanned_by=user,
        )
        assert _is_long_pending(scan) is False


@pytest.mark.django_db
class TestLongPendingBadge:
    def test_a_recent_scan_shows_no_badge(self, client_logged_in, user):
        _backdated_scan(user, 1)
        assert "Long pending" not in _queue_html(client_logged_in)

    def test_an_old_scan_shows_the_badge(self, client_logged_in, user):
        _backdated_scan(user, LONG_PENDING_DAYS + 5)
        assert "Long pending" in _queue_html(client_logged_in)


@pytest.mark.django_db
class TestLongPendingFilter:
    """Not an expiry and not a default filter: the unfiltered queue
    keeps showing every pending scan, old or not. ``?age=old`` only
    exists to narrow it on request.
    """

    def test_no_filter_link_when_nothing_is_old(self, client_logged_in, user):
        _backdated_scan(user, 1)
        html = _queue_html(client_logged_in)
        assert "age=old" not in html

    def test_filter_link_names_the_count(self, client_logged_in, user):
        _backdated_scan(user, LONG_PENDING_DAYS + 1, isbn="9780000000001")
        _backdated_scan(user, LONG_PENDING_DAYS + 2, isbn="9780000000002")
        _backdated_scan(user, 1, isbn="9780000000003")

        response = client_logged_in.get("/ingest/queue/")
        assert response.context["long_pending_count"] == 2
        assert "Show 2 long-pending scans" in response.content.decode()

    def test_unfiltered_queue_still_shows_the_old_scan(
        self, client_logged_in, user
    ):
        """Old scans stay visible by default -- this is not an expiry
        and filtering is opt-in, not the default view."""
        old = _backdated_scan(user, LONG_PENDING_DAYS + 1)
        html = _queue_html(client_logged_in)
        assert old.isbn in html

    def test_filtering_narrows_to_the_old_ones(self, client_logged_in, user):
        recent = _backdated_scan(user, 1, isbn="9780000000001")
        old = _backdated_scan(
            user, LONG_PENDING_DAYS + 1, isbn="9780000000002"
        )

        response = client_logged_in.get("/ingest/queue/", {"age": "old"})
        html = response.content.decode()
        assert old.isbn in html
        assert recent.isbn not in html

    def test_filtering_does_not_reorder_the_survivors(
        self, client_logged_in, user
    ):
        older = _backdated_scan(
            user, LONG_PENDING_DAYS + 10, isbn="9780000000001"
        )
        newer = _backdated_scan(
            user, LONG_PENDING_DAYS + 1, isbn="9780000000002"
        )

        unfiltered = client_logged_in.get("/ingest/queue/").content.decode()
        filtered = client_logged_in.get(
            "/ingest/queue/", {"age": "old"}
        ).content.decode()

        # Both stay newest-first: the more recently backdated scan
        # (still older than the threshold) appears before the older one
        # in both views.
        assert unfiltered.index(newer.isbn) < unfiltered.index(older.isbn)
        assert filtered.index(newer.isbn) < filtered.index(older.isbn)

    def test_empty_filtered_view_says_so(self, client_logged_in, user):
        _backdated_scan(user, 1)
        response = client_logged_in.get("/ingest/queue/", {"age": "old"})
        assert b"No long-pending scans" in response.content

    def test_discarding_from_the_filtered_view_returns_to_it(
        self, client_logged_in, user
    ):
        old = _backdated_scan(user, LONG_PENDING_DAYS + 1)

        response = client_logged_in.post(
            f"/ingest/discard/{old.pk}/", {"from": "old"}
        )
        assert response.status_code == 302
        assert response.url == "/ingest/queue/?age=old"

        old.refresh_from_db()
        assert old.status == "discarded"

    def test_discarding_from_the_filtered_view_removes_the_scan(
        self, client_logged_in, user
    ):
        old = _backdated_scan(user, LONG_PENDING_DAYS + 1)
        client_logged_in.post(f"/ingest/discard/{old.pk}/", {"from": "old"})

        response = client_logged_in.get("/ingest/queue/", {"age": "old"})
        assert old.isbn not in response.content.decode()

    def test_discard_without_the_filter_returns_to_the_plain_queue(
        self, client_logged_in, user
    ):
        old = _backdated_scan(user, LONG_PENDING_DAYS + 1)
        response = client_logged_in.post(f"/ingest/discard/{old.pk}/")
        assert response.url == "/ingest/queue/"


# One title as several catalogers romanize it, so that comparing two
# of them takes difflib and not only an exact match.
SPELLINGS = (
    "Sefer ha-ikarim",
    "Sefer ha-ʻikarim",
    "Sefer ha-iḳarim",
    "Sefer ha-ikkarim",
    "Sefer ha-iqarim",
    "Sefer ha-ʻiḳarim",
)


def _found_by_title(user):
    """A title page scan and the records its search kept: one book in
    several printings, so that every pair of them is compared."""
    return ScanResult.objects.create(
        scan_type="ocr",
        ocr_output={"title": "Sefer ha-ikarim", "date": "1844"},
        candidate_records=[
            {
                "title": title,
                "authors": [named("Albo, Joseph")],
                "date": "1844",
                "publishers": [published_by("Rom", "Vilna")],
                "source_catalog": "NLI",
            }
            for title in SPELLINGS
        ],
        scanned_by=user,
    )


def _comparisons(client, path, **query):
    """The page at *path*, and how many difflib comparisons making it
    took."""
    with patch(
        "sources.score.SequenceMatcher.ratio",
        autospec=True,
        side_effect=SequenceMatcher.ratio,
    ) as ratio:
        page = client.get(path, query)
    return page, ratio.call_count


@pytest.mark.django_db
class TestComparingOnlyWhatIsShown:
    """Laying out a scan's records compares each with the others and
    with the title page, which grows with the square of how many there
    are. Only the open row is laid out; another's records are fetched
    when it is opened."""

    def test_closed_rows_compare_nothing(self, client_logged_in, user):
        newest = _found_by_title(user)
        _, alone = _comparisons(client_logged_in, "/ingest/queue/")
        assert alone > 0

        for _ in range(5):
            _found_by_title(user)
        _, with_more = _comparisons(
            client_logged_in, "/ingest/queue/", open=newest.pk
        )

        assert with_more == alone

    def test_a_closed_row_still_says_what_it_found(
        self, client_logged_in, user, pending_isbn_scan
    ):
        _found_by_title(user)
        text = _queue_text(client_logged_in)
        assert (
            "The C Programming Language 2 records from the Library of "
            "Congress and the National Library of Israel"
        ) in text

    def test_its_records_are_the_open_rows(
        self, client_logged_in, user, pending_isbn_scan
    ):
        _found_by_title(user)
        opened = client_logged_in.get(
            "/ingest/queue/", {"open": pending_isbn_scan.pk}
        )
        fetched = client_logged_in.get(
            f"/ingest/queue/{pending_isbn_scan.pk}/records/",
            {"from": "queue"},
        )

        cards = fetched.content.decode()
        assert fetched.status_code == 200
        assert cards.strip() in opened.content.decode()
        assert f"{confirm_url(pending_isbn_scan)}?from=queue" in cards

    def test_a_scan_no_longer_waiting_has_none(
        self, client_logged_in, pending_isbn_scan
    ):
        pending_isbn_scan.status = "discarded"
        pending_isbn_scan.save()

        fetched = client_logged_in.get(
            f"/ingest/queue/{pending_isbn_scan.pk}/records/",
            {"from": "queue"},
        )

        assert "Use this record" not in fetched.content.decode()
        assert "has been added or discarded" in fetched.content.decode()

    def test_the_barcode_pages_first_answer_compares_one_scan(
        self, client_logged_in, user
    ):
        def scan():
            return ScanResult.objects.create(
                scan_type="isbn",
                isbn="9780000000001",
                candidate_records=_found_by_title(user).candidate_records,
                scanned_by=user,
            )

        ScanResult.objects.filter(scan_type="ocr").delete()
        newest = scan()
        _, alone = _comparisons(client_logged_in, "/ingest/scan/poll/")
        for _ in range(5):
            scan()
        ScanResult.objects.filter(scan_type="ocr").delete()
        _, with_more = _comparisons(
            client_logged_in, "/ingest/scan/poll/", open=newest.pk
        )

        assert alone > 0
        assert with_more == alone
