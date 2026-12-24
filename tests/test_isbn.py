from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client

from ingest.models import ScanResult
from tests.candidates import answers, named, published_by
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
        mock_lookup.assert_called_once_with("9780827609426", progress=None)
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
        mock_lookup.assert_called_once_with("9781234567897", progress=None)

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
