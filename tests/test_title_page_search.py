"""A title page search, from what was read to the order it is shown in.

The readings and the answers are recorded: photographs of two books read
by the model, and what the National Library of Israel gave for them, cut
down to a few records and the fields compared.
"""

from pathlib import Path
from unittest.mock import patch

import pytest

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


@pytest.fixture
def library():
    """The National Library of Israel, giving a recorded answer to a
    query that has the words named for it, and nothing to any other."""

    class Library:
        def __init__(self):
            self.answers = {}
            self.queries = []

        def search(self, query, max_records=20):
            self.queries.append(query)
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


def test_a_catalog_that_fails_is_said_to_have_failed(library):
    library.search = lambda query, max_records: SRUResult(
        success=False, error="HTTP 503"
    )
    result = search_nli(BAVA_METSIA)
    assert result.error == "HTTP 503"
    assert result.records == []
