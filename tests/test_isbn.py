from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client

from ingest.models import ScanResult
from sources.cascade import CascadeResult
from tests.candidates import answers, named, published_by
from tests.phones import phone_path
from tests.scans import scan_with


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


MOCK_RESULTS = {
    "NLI": [
        {
            "title": "ספר מבחן",
            "title_romanized": "Test Book",
            "authors": [named("Test Author")],
            "publishers": [published_by("Test Press", "Jerusalem")],
            "place": "Jerusalem",
            "date": "2020",
            "language": "heb",
            "isbn": "9781234567897",
            "subjects": ["Testing"],
            "series_title": None,
            "series_volume": None,
        }
    ],
    "LC": [
        {
            "title": "Test Book (LC)",
            "title_romanized": None,
            "authors": [named("Test Author")],
            "publishers": [published_by("LC Press", "Washington")],
            "place": "Washington",
            "date": "2020",
            "language": "eng",
            "isbn": "9781234567897",
            "subjects": [],
            "series_title": None,
            "series_volume": None,
        }
    ],
    "DNB": [
        {
            "title": "Test Book (DNB)",
            "title_romanized": None,
            "authors": [named("Test Author")],
            "publishers": [published_by("DNB Verlag", "Frankfurt")],
            "place": "Frankfurt",
            "date": "2020",
            "language": "ger",
            "isbn": "9781234567897",
            "subjects": [],
            "series_title": None,
            "series_volume": None,
        }
    ],
}


@pytest.mark.django_db
class TestIsbnScan:
    def test_requires_login(self, client):
        response = client.get("/ingest/scan/")
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_page_loads(self, client_logged_in):
        response = client_logged_in.get("/ingest/scan/")
        assert response.status_code == 200
        assert b"Scan or enter an ISBN" in response.content
        assert b"isbn-input" in response.content


@pytest.mark.django_db
class TestIsbnLookup:
    def test_requires_login(self, client):
        response = client.post(
            "/ingest/isbn-lookup/", {"isbn": "9781234567897"}
        )
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_get_not_allowed(self, client_logged_in):
        response = client_logged_in.get("/ingest/isbn-lookup/")
        assert response.status_code == 405

    @pytest.mark.parametrize(
        "typed, said",
        [
            (" ", "Enter an ISBN"),
            ("7290000000001x", "is not an ISBN"),
            ("978-0-8276-0942", "is not an ISBN"),
            ("9780827609420", "last digit does not go with the others"),
            ("7290000000008", "is not a valid ISBN"),
            ("0827609427", "last digit does not go with the others"),
        ],
    )
    @patch("ingest.views.isbn_lookup")
    def test_what_is_not_an_isbn_is_not_looked_up(
        self, mock_lookup, client_logged_in, typed, said
    ):
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": typed}
        )
        assert response.status_code == 200
        assert said in " ".join(response.content.decode().split())
        mock_lookup.assert_not_called()
        assert not ScanResult.objects.exists()

    @pytest.mark.parametrize(
        "typed", ["978-0-8276-0942-6", "978 0 8276 0942 6", " 9780827609426 "]
    )
    @patch("ingest.views.isbn_lookup", return_value=answers({}))
    def test_hyphens_and_spaces_are_left_out(
        self, mock_lookup, client_logged_in, typed
    ):
        client_logged_in.post("/ingest/isbn-lookup/", {"isbn": typed})
        mock_lookup.assert_called_once_with(
            "9780827609426", progress=None, again=False
        )
        assert ScanResult.objects.get().isbn == "9780827609426"

    @patch("ingest.views.isbn_lookup")
    def test_returns_candidates(self, mock_lookup, client_logged_in):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "9781234567897"}
        )
        assert response.status_code == 200
        assert b"Test Book" in response.content
        assert b"Test Book (LC)" in response.content
        assert b"Test Book (DNB)" in response.content
        for source in (
            "National Library of Israel",
            "Library of Congress",
            "Deutsche Nationalbibliothek",
        ):
            assert source in response.content.decode()
        assert b"Use this record" in response.content
        mock_lookup.assert_called_once_with(
            "9781234567897", progress=None, again=False
        )

    @patch("ingest.views.isbn_lookup")
    def test_no_results(self, mock_lookup, client_logged_in):
        mock_lookup.return_value = answers(
            {
                "NLI": [],
                "LC": [],
                "DNB": [],
            }
        )
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "0000000000"}
        )
        assert response.status_code == 200
        assert b"No records for ISBN 0000000000" in response.content

    @pytest.mark.parametrize("phone", [True, False])
    @patch("ingest.views.isbn_lookup")
    def test_a_catalog_that_could_not_be_searched_is_named(
        self, mock_lookup, client_logged_in, phone
    ):
        session = client_logged_in.session
        session["phone_scanner"] = phone
        session.save()
        mock_lookup.return_value = answers({}, failed=("NLI", "DNB"))
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "9781234567897"}
        )
        assert (
            "Could not search the National Library of Israel or the "
            "Deutsche Nationalbibliothek."
        ) in response.content.decode()
        scan = ScanResult.objects.get()
        assert scan.unanswered == ["NLI", "DNB"]

    @pytest.mark.parametrize("phone", [True, False])
    @patch("ingest.views.isbn_lookup")
    def test_a_catalog_that_was_not_asked_is_named_with_why(
        self, mock_lookup, client_logged_in, phone
    ):
        session = client_logged_in.session
        session["phone_scanner"] = phone
        session.save()
        mock_lookup.return_value = answers({}, failed=("NLI",)) | {
            "DNB": CascadeResult(
                error="Not asked", unreachable=True, not_asked=True
            )
        }
        response = client_logged_in.post(
            "/ingest/isbn-lookup/", {"isbn": "9781234567897"}
        )
        assert (
            "Could not search the National Library of Israel or the "
            "Deutsche Nationalbibliothek (not asked, because it did not "
            "answer in the last five minutes)."
        ) in " ".join(response.content.decode().split())
        scan = ScanResult.objects.get()
        assert scan.unanswered == ["NLI", "DNB"]
        assert scan.not_asked == ["DNB"]

    @patch("ingest.views.isbn_lookup")
    def test_search_again_from_a_row_asks_every_catalog(
        self, mock_lookup, client_logged_in, user
    ):
        scan = scan_with(
            isbn="9781234567897",
            unanswered=["DNB"],
            not_asked=["DNB"],
            scanned_by=user,
        )
        mock_lookup.return_value = answers(MOCK_RESULTS)
        response = client_logged_in.post(
            "/ingest/isbn-lookup/",
            {"isbn": scan.isbn, "scan_id": scan.pk, "from": "queue"},
        )
        mock_lookup.assert_called_once_with(
            scan.isbn, progress=None, again=True
        )
        scan.refresh_from_db()
        assert (scan.unanswered, scan.not_asked) == ([], [])
        assert "Could not search" not in response.content.decode()

    @patch("ingest.views.isbn_lookup")
    def test_searching_again_keeps_what_a_silent_catalog_gave_before(
        self, mock_lookup, client_logged_in, user
    ):
        scan = scan_with(
            {"title": "From LC", "source_catalog": "LC"},
            {"title": "From NLI", "source_catalog": "NLI"},
            isbn="9781234567897",
            unanswered=["DNB"],
            scanned_by=user,
        )
        mock_lookup.return_value = answers(
            {"NLI": [{"title": "From NLI, again"}]}, failed=("LC",)
        )
        client_logged_in.post(
            "/ingest/isbn-lookup/",
            {"isbn": scan.isbn, "scan_id": scan.pk},
        )
        scan.refresh_from_db()
        assert [c["title"] for c in scan.candidate_records] == [
            "From NLI, again",
            "From LC",
        ]
        assert scan.unanswered == ["LC"]


@pytest.mark.django_db
class TestOneScanPerIsbn:
    """An ISBN waits once in a person's queue, however it is sent."""

    ISBN = "9781234567897"

    def send(self, client, isbn=ISBN, **fields):
        return client.post(
            "/ingest/isbn-lookup/",
            {"isbn": isbn, **fields},
            HTTP_HX_REQUEST="true",
        )

    def said(self, response):
        return " ".join(response.content.decode().split())

    @patch("ingest.views.isbn_lookup")
    def test_sent_again_it_leads_to_the_scan_waiting(
        self, mock_lookup, client_logged_in
    ):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        self.send(client_logged_in)
        again = self.send(client_logged_in)

        scan = ScanResult.objects.get()
        assert f'name="shown" value="{scan.pk}"' in again.content.decode()
        assert (
            f"ISBN {self.ISBN} is already waiting in the queue, so no "
            "second scan was made."
        ) in self.said(again)
        assert "Test Book (LC)" in self.said(again)
        assert again["X-Queue-Count"] == "1"
        mock_lookup.assert_called_once()

    @patch("ingest.views.isbn_lookup")
    def test_the_first_send_says_nothing_of_waiting(
        self, mock_lookup, client_logged_in
    ):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        assert "already waiting" not in self.said(self.send(client_logged_in))

    @patch("ingest.views.isbn_lookup")
    def test_its_ten_digit_form_is_the_same_isbn(
        self, mock_lookup, client_logged_in
    ):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        self.send(client_logged_in)
        again = self.send(client_logged_in, "1-234-56789-X")

        assert ScanResult.objects.count() == 1
        assert "already waiting" in self.said(again)

    @patch("ingest.views.isbn_lookup")
    def test_a_phone_signed_in_by_the_code_counts_as_its_person(
        self, mock_lookup, client_logged_in, user
    ):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        phone = Client()
        phone.get(phone_path(user))
        sent = self.send(phone)
        assert "Sent ISBN 9781234567897 to the queue." in self.said(sent)

        from_computer = self.send(client_logged_in)
        from_phone = self.send(phone)

        assert ScanResult.objects.get().scanned_by == user
        assert "already waiting" in self.said(from_computer)
        assert (
            "ISBN 9781234567897 is already waiting in the queue, so no "
            "second scan was made."
        ) in self.said(from_phone)
        assert "3 records found." in self.said(from_phone)
        mock_lookup.assert_called_once()

    @pytest.mark.parametrize("status", ["confirmed", "discarded"])
    @patch("ingest.views.isbn_lookup")
    def test_once_added_or_discarded_it_makes_a_new_scan(
        self, mock_lookup, client_logged_in, status
    ):
        """A library can own two copies of a book."""
        mock_lookup.return_value = answers(MOCK_RESULTS)
        self.send(client_logged_in)
        ScanResult.objects.update(status=status)

        again = self.send(client_logged_in)

        assert ScanResult.objects.count() == 2
        assert ScanResult.objects.filter(status="pending").count() == 1
        assert "already waiting" not in self.said(again)
        assert mock_lookup.call_count == 2

    @patch("ingest.views.isbn_lookup")
    def test_another_persons_scan_of_it_is_theirs(
        self, mock_lookup, client_logged_in, user
    ):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        other = User.objects.create_user(username="other", password="pw")
        scan_with(isbn=self.ISBN, scanned_by=other)

        self.send(client_logged_in)

        assert ScanResult.objects.filter(scanned_by=user).count() == 1
        assert ScanResult.objects.count() == 2

    @patch("ingest.views.isbn_lookup")
    def test_one_sent_from_elsewhere_during_the_search_is_the_one(
        self, mock_lookup, client_logged_in, user
    ):
        """Two screens can send one ISBN within the seconds a search
        takes."""
        found_elsewhere = []

        def while_searching(*args, **kwargs):
            found_elsewhere.append(scan_with(isbn=self.ISBN, scanned_by=user))
            return answers(MOCK_RESULTS)

        mock_lookup.side_effect = while_searching

        response = self.send(client_logged_in)

        assert list(ScanResult.objects.all()) == found_elsewhere
        assert "already waiting" in self.said(response)

    @patch("ingest.views.isbn_lookup")
    def test_searching_again_from_a_row_that_was_added_keeps_to_one(
        self, mock_lookup, client_logged_in, user
    ):
        mock_lookup.return_value = answers(MOCK_RESULTS)
        added = scan_with(isbn=self.ISBN, scanned_by=user, status="confirmed")
        waiting = scan_with(isbn=self.ISBN, scanned_by=user)

        self.send(client_logged_in, scan_id=added.pk, **{"from": "queue"})

        assert ScanResult.objects.filter(status="pending").get() == waiting
        mock_lookup.assert_not_called()
