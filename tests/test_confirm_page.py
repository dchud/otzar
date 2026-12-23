"""The page that adds a candidate to the catalog, and the way to it and
back."""

import json

import pytest
from django.contrib.auth.models import User
from django.utils.html import strip_tags

from catalog.models import Location, Record
from sources.marc import parse_record
from tests.candidates import marc_record
from tests.scans import confirm_url, scan_with

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    return User.objects.create_user("cataloger", password="pw")


@pytest.fixture
def client(client, user):
    client.force_login(user)
    return client


def _text(response):
    return " ".join(strip_tags(response.content.decode()).split())


class TestThisCopy:
    def _add(self, client, shelves, **fields):
        scan = scan_with({"title": "Sefer ha-Kuzari"})
        response = client.post(
            confirm_url(scan), {"shelves": json.dumps(shelves), **fields}
        )
        return scan, response

    def test_its_shelves_and_notes_are_kept(self, client):
        study = Location.objects.create(label="Study")
        self._add(
            client,
            [{"value": study.pk, "label": "Study"}, {"label": "Attic"}],
            notes="Gift of a friend",
        )
        record = Record.objects.get()
        assert record.notes == "Gift of a friend"
        assert {shelf.label for shelf in record.locations.all()} == {
            "Study",
            "Attic",
        }

    def test_neither_is_needed(self, client):
        _, response = self._add(client, [])
        record = Record.objects.get()
        assert response.status_code == 302
        assert (record.notes, record.locations.count()) == ("", 0)

    def test_a_shelf_that_cannot_be_kept_adds_nothing(self, client):
        """The page says why, with what was typed still there."""
        scan, response = self._add(
            client, [{"label": "Study" * 100}], notes="Signed"
        )
        assert "for a name." in _text(response)
        assert b"Signed" in response.content
        assert not Record.objects.exists()
        scan.refresh_from_db()
        assert scan.status == "pending"

    def test_the_shelves_used_last_are_offered(self, client, user):
        other = User.objects.create_user("other")
        for label, by in (
            ("Attic", user),
            ("Hall", user),
            ("Study", user),
            ("Den", user),
            ("Attic", user),
            ("Cellar", other),
        ):
            shelf, _ = Location.objects.get_or_create(label=label)
            Record.objects.create(title="Book", created_by=by).locations.add(
                shelf
            )
        page = client.get(confirm_url(scan_with({"title": "Book"})))
        offered = [shelf.label for shelf in page.context["shelves_last_used"]]
        assert offered == ["Attic", "Den", "Study"]


class TestTheWayBack:
    @pytest.mark.parametrize(
        "came_from,url",
        [
            ("scan", "/ingest/scan/"),
            ("title", "/ingest/scan-title/"),
            ("queue", "/ingest/queue/"),
            ("old", "/ingest/queue/?age=old"),
        ],
    )
    def test_adding_returns_to_the_list_and_names_the_book(
        self, client, came_from, url
    ):
        scan = scan_with({"title": "Sefer <ha-Kuzari>"})
        response = client.post(confirm_url(scan), {"from": came_from})
        assert response.url == url
        page = client.get(url)
        assert "Added Sefer &lt;ha-Kuzari&gt; to the catalog." in _text(page)
        assert (
            f"/catalog/{Record.objects.get().record_id}/"
            in page.content.decode()
        )

    @pytest.mark.parametrize("came_from", ["", "https://example.com/"])
    def test_with_no_list_it_goes_to_the_record(self, client, came_from):
        scan = scan_with({"title": "Sefer ha-Kuzari"})
        response = client.post(confirm_url(scan), {"from": came_from})
        assert Record.objects.get().record_id in response.url

    @pytest.mark.parametrize(
        "came_from,url",
        [
            ("scan", "/ingest/scan/?open={pk}#scan-{pk}"),
            ("title", "/ingest/queue/?open={pk}#scan-{pk}"),
            ("queue", "/ingest/queue/?open={pk}#scan-{pk}"),
            ("old", "/ingest/queue/?age=old&open={pk}#scan-{pk}"),
        ],
    )
    def test_the_page_links_to_the_records_it_was_chosen_from(
        self, client, came_from, url
    ):
        scan = scan_with({"title": "Sefer ha-Kuzari"})
        page = client.get(confirm_url(scan), {"from": came_from})
        assert page.context["back_url"] == url.format(pk=scan.pk)


class TestTheRestOfARecord:
    """A card loads its notes and MARC when they are opened."""

    @pytest.fixture
    def scan(self):
        return scan_with(
            parse_record(
                marc_record(
                    ("245", "$aSefer ha-Kuzari."),
                    ("500", "$aTranslated from the Arabic."),
                    ("520", "$aA philosophical dialogue."),
                )
            )
        )

    def _source_url(self, scan):
        return confirm_url(scan).replace("/confirm/", "/source/")

    def test_it_is_not_in_the_list(self, client, scan):
        page = client.get("/ingest/queue/").content.decode()
        assert self._source_url(scan) in page
        assert "Translated from the Arabic" not in page

    def test_it_is_there_for_the_asking(self, client, scan):
        text = _text(client.get(self._source_url(scan)))
        assert "A philosophical dialogue." in text
        assert "500 $a Translated from the Arabic." in text

    def test_it_is_on_the_page_that_adds_the_book(self, client, scan):
        text = _text(client.get(confirm_url(scan)))
        assert "500 $a Translated from the Arabic." in text

    def test_a_record_no_longer_on_the_scan(self, client, scan):
        url = self._source_url(scan)
        scan.candidate_records = []
        scan.save()
        assert "searched again" in _text(client.get(url))

    def test_it_asks_for_a_login(self, client, scan):
        client.logout()
        response = client.get(self._source_url(scan))
        assert "/accounts/login/" in response.url


class TestScansOnTheBarcodePage:
    def test_with_nothing_new_the_list_is_left_alone(self, client, user):
        listed = scan_with({"title": "Listed already"}, scanned_by=user)
        response = client.get("/ingest/scan/poll/", {"seen": listed.pk})
        assert response.status_code == 204

    def test_every_answer_names_the_scans_still_waiting(self, client, user):
        listed = scan_with({"title": "Listed already"}, scanned_by=user)
        response = client.get("/ingest/scan/poll/", {"seen": listed.pk})
        assert response["X-Scans-Pending"] == str(listed.pk)
        listed.status = "confirmed"
        listed.save()
        response = client.get("/ingest/scan/poll/", {"seen": listed.pk})
        assert response["X-Scans-Pending"] == ""

    def test_only_scans_not_listed_yet_are_sent(self, client, user):
        listed = scan_with({"title": "Listed already"}, scanned_by=user)
        scan_with({"title": "Just sent"}, scanned_by=user)
        text = _text(
            client.get("/ingest/scan/poll/", {"seen": f"{listed.pk},x"})
        )
        assert "Just sent" in text
        assert "Listed already" not in text

    def test_the_first_answer_opens_one_and_later_ones_come_closed(
        self, client, user
    ):
        listed = scan_with({"title": "Listed already"}, scanned_by=user)
        scan_with({"title": "Just sent"}, scanned_by=user)
        first = client.get("/ingest/scan/poll/").content.decode()
        later = client.get(
            "/ingest/scan/poll/", {"seen": listed.pk}
        ).content.decode()
        assert first.count("<details open>") == 1
        assert "<details open>" not in later

    def test_the_one_just_looked_up_is_not_listed_twice(self, client, user):
        shown = scan_with({"title": "Looked up here"}, scanned_by=user)
        scan_with({"title": "From the phone"}, scanned_by=user)
        text = _text(client.get("/ingest/scan/poll/", {"shown": shown.pk}))
        assert "From the phone" in text
        assert "Looked up here" not in text
