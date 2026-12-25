"""What a search of the catalogs records as it goes, and the page's
questions about it."""

from unittest.mock import MagicMock

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils.html import strip_tags

from ingest.progress import SearchProgress, first_asked, heard, line
from sources import catalogs
from sources.cascade import CascadeResult, isbn_lookup, title_search
from sources.sru import SRUResult

CATALOGS = {catalog.code: catalog for catalog in catalogs.CATALOGS}
TOKEN = "0123456789abcdef0123456789abcdef"

ONE_RECORD = """\
<?xml version="1.0" encoding="UTF-8"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <numberOfRecords>1</numberOfRecords>
  <records><record><recordData>
    <record xmlns="http://www.loc.gov/MARC21/slim">
      <leader>00000nam a2200000 a 4500</leader>
      <controlfield tag="001">test001</controlfield>
      <datafield tag="245" ind1="1" ind2="0">
        <subfield code="a">Test Title</subfield>
      </datafield>
    </record>
  </recordData></record></records>
</searchRetrieveResponse>"""

NONE = """\
<?xml version="1.0" encoding="UTF-8"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <numberOfRecords>0</numberOfRecords>
  <records/>
</searchRetrieveResponse>"""


@pytest.fixture
def clients(monkeypatch):
    """A stand-in for each catalog's client, by its code. Each has one
    record for every query."""
    clients = {code: MagicMock() for code in CATALOGS}
    for client in clients.values():
        client.search.return_value = SRUResult(success=True, data=ONE_RECORD)
    monkeypatch.setattr(
        "sources.cascade.client_for", lambda catalog: clients[catalog.code]
    )
    return clients


def _have_nothing(clients, *codes):
    for code in codes:
        clients[code].search.return_value = SRUResult(success=True, data=NONE)


class Heard:
    """A progress that keeps what it is told, in order."""

    def __init__(self):
        self.told = []

    def __call__(self, catalog, answer):
        self.told.append((catalog.code, answer is not None))


class TestWhatASearchTells:
    def test_each_catalog_is_told_as_it_is_asked_and_as_it_answers(
        self, clients
    ):
        heard = Heard()
        isbn_lookup("9780123456786", progress=heard)
        first = ("NLI", "LC", "DNB")
        assert heard.told[:3] == [(code, False) for code in first]
        assert sorted(heard.told[3:]) == sorted((c, True) for c in first)

    def test_the_last_resort_is_told_of_only_when_it_is_asked(self, clients):
        heard = Heard()
        isbn_lookup("9780123456786", progress=heard)
        assert {code for code, _ in heard.told} == {"NLI", "LC", "DNB"}

        _have_nothing(clients, "NLI", "LC", "DNB")
        heard = Heard()
        isbn_lookup("9780123456786", progress=heard)
        assert heard.told[6:9] == [
            ("K10PLUS", False),
            ("PENN", False),
            ("UMN", False),
        ]

    def test_a_title_search_tells_of_the_catalogs_it_asks(self, clients):
        heard = Heard()
        title_search({"title": "Talmud"}, progress=heard)
        assert {code for code, _ in heard.told} == {"NLI", "LC"}

    def test_trouble_in_telling_costs_the_search_nothing(self, clients):
        def broken(catalog, answer):
            raise RuntimeError("no room on the disk")

        found = isbn_lookup("9780123456786", progress=broken)
        assert all(answer.records for answer in found.values())


class TestLines:
    def test_each_state(self):
        nli = CATALOGS["NLI"]
        assert line(nli, None)["state"] == "asking"
        found = line(nli, CascadeResult(records=[{}, {}]))
        assert (found["state"], found["found"]) == ("found", 2)
        assert line(nli, CascadeResult())["state"] == "nothing"
        assert line(nli, CascadeResult(error="timed out"))["state"] == (
            "unanswered"
        )
        not_asked = CascadeResult(
            error="not asked", unreachable=True, not_asked=True
        )
        assert line(nli, not_asked)["state"] == "not asked"

    def test_a_catalog_that_found_records_and_failed_once_found_them(self):
        answer = CascadeResult(records=[{}], error="timed out")
        assert line(CATALOGS["NLI"], answer)["state"] == "found"

    def test_the_first_asked_leave_out_the_last_resort(self):
        names = [line["name"] for line in first_asked("isbn")]
        assert names == [
            "National Library of Israel",
            "Library of Congress",
            "Deutsche Nationalbibliothek",
        ]
        assert [line["name"] for line in first_asked("title")] == [
            "National Library of Israel",
            "Library of Congress",
        ]


@pytest.mark.django_db
class TestTheRecord:
    @pytest.fixture
    def user(self):
        return User.objects.create_user("cataloger", password="pw")

    def test_it_is_kept_by_user_and_token(self, rf, user):
        request = rf.post("/", {"progress": TOKEN})
        request.user = user
        progress = SearchProgress.for_request(request)
        progress(CATALOGS["NLI"], None)
        progress(CATALOGS["LC"], CascadeResult(records=[{}]))
        progress(CATALOGS["NLI"], CascadeResult())

        assert [(x["name"], x["state"]) for x in heard(user, TOKEN)] == [
            ("National Library of Israel", "nothing"),
            ("Library of Congress", "found"),
        ]
        other = User.objects.create_user("another", password="pw")
        assert heard(other, TOKEN) is None

    @pytest.mark.parametrize("token", ["", "short", TOKEN.upper(), "../x"])
    def test_no_token_keeps_no_record(self, rf, user, token):
        request = rf.post("/", {"progress": token})
        request.user = user
        assert SearchProgress.for_request(request) is None
        assert heard(user, token) is None


@pytest.mark.django_db
class TestThePagesQuestion:
    @pytest.fixture
    def user(self):
        return User.objects.create_user("cataloger", password="pw")

    @pytest.fixture
    def client(self, client, user):
        client.force_login(user)
        return client

    def _ask(self, client, token=TOKEN):
        return client.get(reverse("search_progress"), {"progress": token})

    def test_with_nothing_heard_it_gets_no_content(self, client):
        assert self._ask(client).status_code == 204

    def test_it_gets_each_catalogs_line(self, client, clients):
        _have_nothing(clients, "LC")
        clients["DNB"].search.return_value = SRUResult(
            success=False, error="timed out"
        )
        client.post(
            reverse("isbn_lookup"),
            {"isbn": "9780123456786", "progress": TOKEN},
        )
        response = self._ask(client)
        assert response.status_code == 200
        text = " ".join(strip_tags(response.content.decode()).split())
        assert "National Library of Israel: found 1 record" in text
        assert "Library of Congress: nothing found" in text
        assert "Deutsche Nationalbibliothek: no answer" in text
        assert "K10plus" not in text
        assert "no-cache" in response["Cache-Control"]

    def test_a_catalog_not_asked_says_why(self, client, clients):
        clients["DNB"].search.return_value = SRUResult(
            success=False, error="timed out"
        )
        for isbn in ("9780123456786", "9780827609426"):
            client.post(
                reverse("isbn_lookup"), {"isbn": isbn, "progress": TOKEN}
            )
        text = " ".join(strip_tags(self._ask(client).content.decode()).split())
        assert (
            "Deutsche Nationalbibliothek: not asked, because it did not "
            "answer in the last five minutes"
        ) in text
        assert "National Library of Israel: found 1 record" in text
        assert clients["DNB"].search.call_count == 1

    def test_a_title_page_search_is_recorded_too(self, client, clients):
        from ingest.models import ScanResult

        scan = ScanResult.objects.create(
            scan_type="ocr", status="pending", ocr_output={"title": "Talmud"}
        )
        client.post(
            reverse("title_page_upload"),
            {
                "action": "search",
                "scan_id": scan.pk,
                "title": "Talmud",
                "progress": TOKEN,
            },
        )
        text = strip_tags(self._ask(client).content.decode())
        assert "National Library of Israel: found 1 record" in text
        assert "Deutsche" not in text

    def test_it_asks_for_a_login(self, client):
        client.logout()
        assert "/accounts/login/" in self._ask(client).url
