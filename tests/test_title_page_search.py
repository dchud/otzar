"""A title page search, from what was read to the order it is shown in.

The readings and the answers are recorded: photographs of two books read
by the model, and what the National Library of Israel gave for them, cut
down to a few records and the fields compared.
"""

from pathlib import Path
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils.html import strip_tags

from ingest.models import ScanResult
from sources.cascade import MAX_RECORDS, title_search
from sources.catalogs import CATALOGS
from sources.score import rank_candidates
from sources.sru import SRUResult

NLI = next(catalog for catalog in CATALOGS if catalog.code == "NLI")
ANSWERS = Path(__file__).parent / "fixtures" / "sru"

MISHNAH_BERURAH = {
    "title": "משנה ברורה",
    "subtitle": "והוא פירוש יפה ומנפה על שולחן ערוך אורח חיים",
    "publisher": None,
    "place": None,
    "date": 'שנת תש"ע לפ"ק',
    "title_romanized": "Mishnah berurah",
    "author": "ישראל מאיר ברבי אריה זאב הכהן",
    "author_romanized": "Yisraʼel Me'ir ben Aryeh Ze'ev ha-Kohen",
    "edition": ("הוצאה חדשה מנוקדת ומפסקת ובפענוח ראשי תיבות, ובהגהה מדוקדקת"),
}
COVER = {
    **dict.fromkeys(MISHNAH_BERURAH),
    "title": "ספר משנה ברורה",
    "subtitle": "המנוקד",
}
BAVA_METSIA = {
    "title": "מסכת בבא מציעא מן תלמוד בבלי",
    "publisher": 'הוצאת ח. וגשל בע"מ',
    "place": "ירושלים",
}

NOTHING = '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><numberOfRecords>0</numberOfRecords></searchRetrieveResponse>'

# The words of the search for a volume, and of the search for its set.
TRACTATE = ("בבא מציעא",)
SET = ('"תלמוד בבלי"',)
TIMED_OUT = SRUResult(success=False, error="Request timed out after 30s")
REFUSED = SRUResult(success=False, error="Unsupported index", refused=True)


@pytest.fixture
def library():
    """The National Library of Israel, giving a recorded answer to a
    query that has the words named for it, failing one that has the
    words named among its failures, and giving nothing to any other."""

    class Library:
        def __init__(self):
            self.answers = {}
            self.failures = {}
            self.queries = []

        def search(self, query, max_records=20):
            self.queries.append(query)
            for words, failure in self.failures.items():
                if all(word in query for word in words):
                    return failure
            for words, name in self.answers.items():
                if all(word in query for word in words):
                    return SRUResult(
                        success=True, data=(ANSWERS / name).read_text()
                    )
            return SRUResult(success=True, data=NOTHING)

    library = Library()
    with (
        patch("sources.cascade.client_for", lambda catalog: library),
        patch("sources.cascade.searched_by_title", lambda: [NLI]),
    ):
        yield library


def search_nli(metadata):
    return title_search(metadata)["NLI"]


def ranked(metadata):
    records = search_nli(metadata).records
    return [record for record, _ in rank_candidates(metadata, records)]


def publishers(record):
    return [publisher["name"] for publisher in record["publishers"]]


class TestAMuchReprintedBook:
    @pytest.fixture(autouse=True)
    def answers(self, library):
        library.answers[("משנה ברורה",)] = "mishnah_berurah_2009_2010_nli.xml"

    def test_both_years_a_hebrew_one_covers_are_asked_for(self, library):
        search_nli(MISHNAH_BERURAH)
        (query,) = library.queries
        assert query == (
            'alma.title="משנה ברורה" AND '
            '(alma.main_pub_date="2009" OR alma.main_pub_date="2010")'
        )

    def test_the_printing_in_hand_comes_first(self):
        first = ranked(MISHNAH_BERURAH)[0]
        assert publishers(first) == ["לשם ספרי איכות"]
        assert first["date"] == 'תשס"ט.'

    def test_the_book_comes_before_the_books_about_it(self):
        titles = [record["title"] for record in ranked(COVER)]
        assert len(titles) == 7
        assert all("משנה ברורה" in title[:30] for title in titles[:4])
        about = ("שאלות ותשובות", "ספר מאור ההלכה", "דיני שבת")
        assert all(title.startswith(about) for title in titles[4:])


class TestAVolumeOfTheTalmud:
    @pytest.fixture(autouse=True)
    def answers(self, library):
        library.answers = {
            ("בבא מציעא", "ירושלים"): "bava_metsia_jerusalem_nli.xml",
            ('"תלמוד בבלי"', "וגשל"): "bavli_vagshal_nli.xml",
        }

    def test_the_set_it_is_part_of_is_searched_for_too(self, library):
        result = search_nli(BAVA_METSIA)
        assert library.queries[-1] == (
            'alma.title="תלמוד בבלי" AND alma.publisher all "וגשל"'
        )
        assert result.step == "title+place"
        assert [also.step for also in result.also] == ["set+publisher"]
        assert len(result.records) == 7

    def test_its_publishers_sets_come_first(self):
        records = ranked(BAVA_METSIA)
        for record in records[:2]:
            assert record["title"].startswith("מסכת ... מן תלמוד בבלי")
            assert any("וגשל" in name for name in publishers(record))

    def test_then_the_tractate_and_then_the_publishers_other_tractates(self):
        titles = [record["title"] for record in ranked(BAVA_METSIA)]
        assert all("בבא מציעא" in title for title in titles[2:4])
        assert all("בבא מציעא" not in title for title in titles[4:])

    def test_the_set_alone_is_found_when_nothing_has_the_tractate(
        self, library
    ):
        del library.answers[("בבא מציעא", "ירושלים")]
        result = search_nli(BAVA_METSIA)
        assert result.step == ""
        assert len(result.records) == 5

    def test_the_year_narrows_a_list_too_long_to_be_given_whole(
        self, library, tmp_path
    ):
        answer = (ANSWERS / "bavli_vagshal_nli.xml").read_text()
        long = tmp_path / "long.xml"
        long.write_text(answer.replace(">5</", f">{MAX_RECORDS + 1}</"))
        library.answers[('"תלמוד בבלי"', "וגשל")] = long
        result = search_nli({**BAVA_METSIA, "date": 'תשנ"ב'})
        assert library.queries[-1].endswith(
            '(alma.main_pub_date="1991" OR alma.main_pub_date="1992")'
        )
        assert [also.step for also in result.also] == [
            "set+publisher",
            "set+publisher+date",
        ]
        # Each record once, though both answers had it.
        assert len(result.records) == 7

    def test_a_set_is_not_asked_for_without_a_publisher(self, library):
        search_nli({**BAVA_METSIA, "publisher": ""})
        assert not any('"תלמוד בבלי"' in query for query in library.queries)

    def test_another_book_has_no_set(self, library):
        search_nli({**MISHNAH_BERURAH, "publisher": "לשם"})
        assert not any("תלמוד" in query for query in library.queries)

    def test_what_the_volume_search_found_is_kept_when_the_set_search_fails(
        self, library
    ):
        library.failures[SET] = TIMED_OUT
        result = search_nli(BAVA_METSIA)
        assert '"תלמוד בבלי"' in library.queries[-1]
        assert result.step == "title+place"
        assert len(result.records) == 2
        assert result.error == ""

    def test_what_the_set_search_found_is_kept_when_the_volume_is_refused(
        self, library
    ):
        library.failures[TRACTATE] = REFUSED
        result = search_nli(BAVA_METSIA)
        assert [also.step for also in result.also] == ["set+publisher"]
        assert len(result.records) == 5
        assert result.error == ""

    def test_the_set_is_not_asked_for_when_the_catalog_cannot_be_reached(
        self, library
    ):
        library.failures[TRACTATE] = TIMED_OUT
        result = search_nli(BAVA_METSIA)
        assert not any('"תלמוד בבלי"' in query for query in library.queries)
        assert len(library.queries) == 1
        assert result.error == "Request timed out after 30s"
        assert result.records == []

    def test_neither_search_finding_anything_with_one_unanswered_is_a_failure(
        self, library
    ):
        del library.answers[("בבא מציעא", "ירושלים")]
        library.failures[SET] = TIMED_OUT
        result = search_nli(BAVA_METSIA)
        assert result.error == "Request timed out after 30s"
        assert result.records == []

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        "failures, found",
        [({}, 7), ({SET: TIMED_OUT}, 2), ({TRACTATE: REFUSED}, 5)],
        ids=["both found", "set unanswered", "volume refused"],
    )
    def test_the_page_the_scan_and_the_progress_agree_on_what_it_found(
        self, library, client, django_user_model, failures, found
    ):
        library.failures = failures
        page, scan, progress = self.searched(client, django_user_model)
        assert len(scan.candidate_records) == found
        assert scan.unanswered == []
        assert f"{found} records" in page
        assert "Could not search" not in page
        assert f"National Library of Israel: found {found} records" in (
            progress
        )

    @pytest.mark.django_db
    def test_the_page_the_scan_and_the_progress_agree_it_could_not_be_searched(
        self, library, client, django_user_model
    ):
        library.failures[TRACTATE] = TIMED_OUT
        page, scan, progress = self.searched(client, django_user_model)
        assert scan.candidate_records == []
        assert scan.unanswered == ["NLI"]
        assert "No records" in page
        assert "Could not search the National Library of Israel." in page
        assert "National Library of Israel: no answer" in progress

    def searched(self, client, django_user_model):
        """Search for the volume from its title page: the text of the
        results, the scan they are stored on, and the text of the
        progress line."""
        client.force_login(django_user_model.objects.create_user("cataloger"))
        scan = ScanResult.objects.create(
            scan_type="ocr", status="pending", ocr_output=BAVA_METSIA
        )
        token = "0123456789abcdef0123456789abcdef"
        page = client.post(
            reverse("title_page_upload"),
            {
                "action": "search",
                "scan_id": scan.pk,
                "progress": token,
                **BAVA_METSIA,
            },
        )
        progress = client.get(reverse("search_progress"), {"progress": token})
        scan.refresh_from_db()
        return _text(page), scan, _text(progress)


def _text(response):
    return " ".join(strip_tags(response.content.decode()).split())


def test_a_catalog_that_fails_is_said_to_have_failed(library):
    library.search = lambda query, max_records: SRUResult(
        success=False, error="HTTP 503"
    )
    result = search_nli(BAVA_METSIA)
    assert result.error == "HTTP 503"
    assert result.records == []


@pytest.mark.django_db
class TestWhenTheCatalogDidNotAnswer:
    """The title page was searched for a moment ago, and the National
    Library of Israel did not answer. Searching from the form does not
    ask it again; a row's Search again does."""

    @pytest.fixture
    def search(self, library, client, django_user_model):
        """Search for the volume from its title page, with whatever more
        is *sent*: the text of the results, the scan they are stored on,
        and the text of the progress lines."""
        client.force_login(django_user_model.objects.create_user("cataloger"))
        scan = ScanResult.objects.create(
            scan_type="ocr", status="pending", ocr_output=BAVA_METSIA
        )
        token = "0123456789abcdef0123456789abcdef"

        def search(**sent):
            page = client.post(
                reverse("title_page_upload"),
                {
                    "action": "search",
                    "scan_id": scan.pk,
                    "progress": token,
                    **BAVA_METSIA,
                    **sent,
                },
            )
            progress = client.get(
                reverse("search_progress"), {"progress": token}
            )
            scan.refresh_from_db()
            return _text(page), scan, _text(progress)

        library.failures[TRACTATE] = TIMED_OUT
        search()
        library.failures.clear()
        library.queries.clear()
        library.answers = {
            ("בבא מציעא", "ירושלים"): "bava_metsia_jerusalem_nli.xml"
        }
        return search

    def test_searching_from_the_form_does_not_ask_it(self, library, search):
        page, scan, progress = search()
        assert library.queries == []
        assert (
            "Could not search the National Library of Israel (not asked, "
            "because it did not answer in the last five minutes)."
        ) in page
        assert (
            "NLI: not asked, because it did not answer in the last five minutes"
            in (page)
        )
        assert (
            "National Library of Israel: not asked, because it did not "
            "answer in the last five minutes"
        ) in progress
        assert (scan.unanswered, scan.not_asked) == (["NLI"], ["NLI"])

    def test_search_again_from_its_row_asks_it(self, library, search):
        page, scan, progress = search(**{"from": "queue"})
        assert library.queries
        assert "Could not search" not in page
        assert "Search again" not in page
        assert (scan.unanswered, scan.not_asked) == ([], [])
        assert "National Library of Israel: found 2 records" in progress
