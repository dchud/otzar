"""Tests for scoring catalog candidates against a title-page reading.

The pure scorer lives in ``sources.score`` and its normalizers in
``sources.normalize``; the view-level tests at the end prove that the
candidate table is ordered by that score across catalogs.

The catalog records come from the real SRU fixtures in
``tests.test_marc`` -- LC with 880 linkage, NLI with Hebrew fields and a
gematria date, DNB, and a multi-volume set -- reached through the module
object so pytest does not collect that module's tests a second time.
"""

from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.utils.html import strip_tags

from ingest.models import ScanResult
from ingest.views import MOST_FOUND
from sources.cascade import CascadeResult
from sources.marc import extract_marc_records, parse_record
from sources.normalize import (
    extract_years,
    hebrew_year_to_gregorian,
    match_tokens,
)
from sources.score import (
    AGREED,
    AGREED_AT,
    DISAGREED,
    PARTIAL,
    WEIGHTS,
    rank_candidates,
    score_candidate,
)
from tests import test_marc as marc_fixtures
from tests.candidates import answers, named, published_by
from tests.scans import scan_with


def _parsed(sru_xml: str) -> dict:
    _, records = extract_marc_records(sru_xml)
    return parse_record(records[0])


@pytest.fixture()
def lc_record():
    """LC pattern: romanised 245/100 with Hebrew in linked 880 fields."""
    return _parsed(marc_fixtures.LC_SRU_XML)


@pytest.fixture()
def nli_record():
    """NLI pattern: Hebrew in the primary fields, gematria in 260$c."""
    return _parsed(marc_fixtures.NLI_SRU_XML)


@pytest.fixture()
def dnb_record():
    """A record with no Hebrew anywhere."""
    return _parsed(marc_fixtures.DNB_SRU_XML)


@pytest.fixture()
def set_record():
    """A multi-volume set: part in 245 $n/$p, contributors in 700s."""
    return _parsed(marc_fixtures.MULTIVOLUME_SRU_XML)


def _verdicts(match) -> dict:
    return {v.field: v for v in match.verdicts}


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


class TestMatchTokens:
    def test_marc_display_punctuation_is_not_a_token(self):
        assert match_tokens("Halakhic man / a philosophical essay.") == {
            "halakhic",
            "man",
            "philosophical",
            "essay",
        }

    def test_case_folded(self):
        assert match_tokens("Sefer Press") == match_tokens("SEFER PRESS")

    def test_typographic_and_ascii_gershayim_agree(self):
        assert match_tokens("רש״י") == match_tokens('רש"י') == {"רשי"}

    def test_typographic_and_ascii_geresh_agree(self):
        assert (
            match_tokens("סולובייצ׳יק")
            == match_tokens("סולובייצ'יק")
            == match_tokens("סולובייצ’יק")
        )

    def test_niqqud_stripped(self):
        assert match_tokens("שָׁלוֹם") == {"שלום"}

    def test_latin_diacritics_and_ayin_marks_stripped(self):
        # ALA-LC romanization: ḥ carries a dot, ʻ stands for ayin.
        assert match_tokens("Ha-ḥayim ʻal") == {"ha", "hayim", "al"}

    def test_maqaf_separates_words(self):
        assert match_tokens("בית־המדרש") == {"בית", "המדרש"}

    def test_single_character_tokens_dropped(self):
        # Abbreviation fragments and initials: "N.Y.", "A.Z."
        assert match_tokens("Brooklyn, N.Y.") == {"brooklyn"}
        assert match_tokens("דפוס א.ז. וו. סאלאט") == {"דפוס", "וו", "סאלאט"}

    def test_empty_and_none(self):
        assert match_tokens("") == frozenset()
        assert match_tokens(None) == frozenset()
        assert match_tokens(" / : ") == frozenset()


# ---------------------------------------------------------------------------
# Years
# ---------------------------------------------------------------------------


class TestExtractYears:
    @pytest.mark.parametrize(
        "value",
        [
            "1999",
            "[1999]",
            "c1999",
            "©1999",
            "1999.",
            "[1999?]",
            "5759 [1999]",
        ],
    )
    def test_catalog_date_forms(self, value):
        assert extract_years(value) == {1999}

    def test_range(self):
        assert extract_years("1994-2003") == {1994, 2003}

    def test_no_year(self):
        assert extract_years("n.d.") == frozenset()
        assert extract_years("") == frozenset()
        assert extract_years(None) == frozenset()

    def test_gematria_year(self):
        # The NLI fixture's 260$c; its 008 says 1887.
        assert extract_years('תרמ"ז.') == {1887}

    def test_gematria_with_typographic_gershayim(self):
        assert extract_years("תשע״ד") == {2014}

    def test_gematria_with_thousands(self):
        assert extract_years("ה'תשפ\"ה") == {2025}

    def test_gematria_beside_gregorian(self):
        assert extract_years('תשע"ד (2014)') == {2014}

    def test_lefrat_katan_is_not_a_year(self):
        # "לפ"ק" follows the year on a title page and is not one.
        assert extract_years('תרמ"ז לפ"ק') == {1887}

    def test_word_without_gershayim_is_not_a_year(self):
        # "שנת" (year) sums to 750 but is a word, not a year.
        assert extract_years("שנת") == frozenset()

    @pytest.mark.parametrize(
        "value, years",
        [
            ("1350", {1350}),
            ("[985]", {985}),
            ("[ca. 850]", {850}),
            ("[between 980 and 1020?]", {980, 1020}),
            ("[ca. 50]", {50}),
        ],
    )
    def test_any_number_in_a_date_is_a_year(self, value, years):
        assert extract_years(value) == years

    @pytest.mark.parametrize(
        "value, years",
        [
            # LC gives a Hebrew year without its thousands, and the
            # Gregorian years it falls in after it.
            ("735 [1974 or 1975]", {1974, 1975}),
            ("298-299 [1538-1539]", {1538, 1539}),
            ("762- [2001-", {2001}),
            (
                "765-<771> [2004 or 2005-<2010 or 2011>]",
                {2004, 2005, 2010, 2011},
            ),
            ("[744 i.e. 1984]", {1984}),
            ("[5]759 [1998 or 1999]", {1998, 1999}),
            ("[5]759", frozenset()),
            ("5759", frozenset()),
        ],
    )
    def test_a_hebrew_year_in_digits_is_not_a_gregorian_one(
        self, value, years
    ):
        assert extract_years(value) == years

    @pytest.mark.parametrize(
        "value, years",
        [
            ("[199-]", frozenset()),
            ("[19--?]", frozenset()),
            ("[18th century]", frozenset()),
            ("1990s", frozenset()),
            ("[19--?]-1905", {1905}),
            ("1999 (2nd printing 2001)", {1999, 2001}),
        ],
    )
    def test_a_decade_or_a_century_is_not_a_year(self, value, years):
        assert extract_years(value) == years

    @pytest.mark.parametrize(
        "value, years",
        [
            ("June 1, 1999", {1999}),
            ("Jun 01, 1999", {1999}),
            ("1999-06-01", {1999}),
            ("1952-67.", {1952}),
            ("1720/21", {1720}),
            ("37, 1960]", {1960}),
        ],
    )
    def test_a_short_number_beside_a_year_is_part_of_its_date(
        self, value, years
    ):
        assert extract_years(value) == years


class TestHebrewYearToGregorian:
    def test_final_letter_counts_at_base_value(self):
        # תש"ן: final nun is 50, so 5750, the year 1990.
        assert hebrew_year_to_gregorian('תש"ן') == 1990

    def test_out_of_range_is_rejected(self):
        assert hebrew_year_to_gregorian('לפ"ק') is None

    def test_plain_word_is_rejected(self):
        assert hebrew_year_to_gregorian("שנת") is None
        assert hebrew_year_to_gregorian("") is None


# ---------------------------------------------------------------------------
# Title
# ---------------------------------------------------------------------------


class TestTitle:
    def test_hebrew_page_title_against_lc_880(self, lc_record):
        match = score_candidate({"title": "איש ההלכה"}, lc_record)
        assert _verdicts(match)["title"].verdict == AGREED

    def test_romanized_page_title_against_lc_245(self, lc_record):
        match = score_candidate({"title_romanized": "Halakhic man"}, lc_record)
        assert _verdicts(match)["title"].verdict == AGREED

    def test_hebrew_page_title_against_nli_245(self, nli_record):
        match = score_candidate({"title": "ספר מאה שערים"}, nli_record)
        assert _verdicts(match)["title"].verdict == AGREED

    def test_subtitle_in_245b_does_not_count_against(self, nli_record):
        # The record's $b is a subtitle the page reading kept separate.
        match = score_candidate({"title": "מאה שערים"}, nli_record)
        assert _verdicts(match)["title"].similarity == 1.0

    def test_hebrew_prefix_letter_is_a_near_match(self, nli_record):
        match = score_candidate({"title": "ספר מאה השערים"}, nli_record)
        assert _verdicts(match)["title"].verdict == AGREED

    def test_agreement_in_either_script_counts(self, lc_record):
        # The romanization the OCR produced differs from the catalog's,
        # but the Hebrew agrees, and the Hebrew is what was photographed.
        match = score_candidate(
            {"title": "איש ההלכה", "title_romanized": "Ish ha-halakhah"},
            lc_record,
        )
        assert _verdicts(match)["title"].verdict == AGREED

    def test_different_title_disagrees(self, lc_record):
        match = score_candidate({"title": "ספר תהלים"}, lc_record)
        assert _verdicts(match)["title"].verdict == DISAGREED

    def test_hebrew_only_page_against_record_with_no_hebrew(self, dnb_record):
        # Nothing to compare: no verdict rather than a disagreement.
        match = score_candidate({"title": "איש ההלכה"}, dnb_record)
        assert "title" not in _verdicts(match)

    def test_romanized_only_page_against_hebrew_only_record(self, nli_record):
        match = score_candidate(
            {"title_romanized": "Sefer meah shearim"}, nli_record
        )
        assert "title" not in _verdicts(match)

    def test_part_title_of_a_set_record(self, set_record):
        # A photographed volume names its part; the set record carries
        # that in 245 $p, outside ``title``.
        match = score_candidate(
            {"title_romanized": "Rashi Sefer Mishpatim"}, set_record
        )
        assert _verdicts(match)["title"].verdict == AGREED


# ---------------------------------------------------------------------------
# Author
# ---------------------------------------------------------------------------


class TestWhichTitleIsTheTitle:
    @staticmethod
    def _similarity(page, record):
        match = score_candidate({"title": page}, {"title": record})
        return _verdicts(match)["title"].similarity

    @pytest.mark.parametrize(
        "record",
        [
            "משנה ברורה",
            "ספר משנה ברורה /",
            "משנה ברורה : והוא פירוש יפה על שלחן ערוך אורח חיים",
        ],
    )
    @pytest.mark.parametrize("page", ["משנה ברורה", "ספר משנה ברורה"])
    def test_one_that_runs_on_is_still_the_title(self, page, record):
        assert self._similarity(page, record) == 1.0

    @pytest.mark.parametrize(
        "record",
        [
            "שערי הלכה : על משנה ברורה",
            "ספר ביאורים ומוספים על משנה ברורה",
            "דיני שבת במטבח : עיקרי דברי המשנה ברורה",
        ],
    )
    def test_a_book_about_it_is_not_it(self, record):
        assert self._similarity("ספר משנה ברורה", record) < AGREED_AT

    def test_words_in_front_on_the_page_count_less_than_a_book_about_it(self):
        page = "חלק חמישי משנה ברורה"
        assert self._similarity(page, "משנה ברורה") > self._similarity(
            page, "שערי הלכה על משנה ברורה"
        )


class TestAuthor:
    def test_inverted_catalog_form_against_page_order(self, nli_record):
        match = score_candidate({"author": "יצחק הורוויץ"}, nli_record)
        assert _verdicts(match)["author"].verdict == AGREED

    def test_typographic_geresh_against_ascii_in_880(self, lc_record):
        match = score_candidate({"author": "יוסף דב סולובייצ׳יק"}, lc_record)
        assert _verdicts(match)["author"].verdict == AGREED

    def test_romanized_page_author_against_100(self, lc_record):
        match = score_candidate(
            {"author_romanized": "Joseph Dov Soloveitchik"}, lc_record
        )
        assert _verdicts(match)["author"].verdict == AGREED

    def test_additional_author_counts(self, set_record):
        # The page names the translator; the record has him in a 700.
        match = score_candidate(
            {"author_romanized": "Yisrael Isser Zvi Herczeg"}, set_record
        )
        assert _verdicts(match)["author"].verdict == AGREED

    def test_honorifics_on_the_page_are_ignored(self, nli_record):
        match = score_candidate(
            {"author": 'מאת הרב יצחק הורוויץ זצ"ל'}, nli_record
        )
        assert _verdicts(match)["author"].verdict == AGREED

    def test_surname_only_record_form_agrees(self, set_record):
        match = score_candidate({"author_romanized": "Rabbi Gold"}, set_record)
        assert _verdicts(match)["author"].verdict == AGREED

    def test_different_author_disagrees(self, nli_record):
        match = score_candidate({"author": "משה בן מימון"}, nli_record)
        assert _verdicts(match)["author"].verdict == DISAGREED

    def test_dates_in_the_heading_do_not_count_against_it(self):
        record = {"authors": [named("הורוויץ, יצחק, 1765-1840")]}
        match = score_candidate({"author": "יצחק סג״ל איש הורוויץ"}, record)
        assert _verdicts(match)["author"].verdict == AGREED

    def test_no_author_on_record_is_not_compared(self):
        record = parse_record(
            marc_fixtures._record_with_245(
                '    <subfield code="a">Anonymous treatise.</subfield>'
            )
        )
        match = score_candidate({"author": "יצחק הורוויץ"}, record)
        assert "author" not in _verdicts(match)


# ---------------------------------------------------------------------------
# Publisher and place
# ---------------------------------------------------------------------------


class TestPublisherAndPlace:
    def test_corporate_suffix_and_marc_punctuation(self, lc_record):
        match = score_candidate({"publisher": "Sefer Press, Ltd."}, lc_record)
        assert _verdicts(match)["publisher"].verdict == AGREED

    def test_hebrew_generic_publishing_words_ignored(self, nli_record):
        # 260$b is "דפוס א.ז. וו. סאלאט": a printing house.
        match = score_candidate({"publisher": "בדפוס סאלאט"}, nli_record)
        assert _verdicts(match)["publisher"].verdict == AGREED

    def test_any_of_several_publishers_can_agree(self):
        record = {"publishers": [published_by("Koren"), published_by("Toby")]}
        match = score_candidate({"publisher": "Toby Press"}, record)
        assert _verdicts(match)["publisher"].verdict == AGREED

    def test_publisher_in_a_different_script_is_not_compared(self, lc_record):
        match = score_candidate({"publisher": "הוצאת ספר"}, lc_record)
        assert "publisher" not in _verdicts(match)

    def test_place_abbreviation_against_full_form(self):
        record = {"place": "Brooklyn, N.Y. :"}
        match = score_candidate({"place": "Brooklyn, New York"}, record)
        assert _verdicts(match)["place"].verdict == AGREED

    def test_hebrew_place_with_marc_punctuation(self, nli_record):
        # 260$a is "לעמבערג :" (Lemberg in Yiddish orthography).
        match = score_candidate({"place": "לעמבערג"}, nli_record)
        assert _verdicts(match)["place"].verdict == AGREED

    def test_different_place_disagrees(self, lc_record):
        match = score_candidate({"place": "Tel Aviv"}, lc_record)
        assert _verdicts(match)["place"].verdict == DISAGREED


# ---------------------------------------------------------------------------
# Date
# ---------------------------------------------------------------------------


class TestDate:
    @pytest.mark.parametrize(
        "record_date", ["[1999]", "c1999", "1994-2003", "1999."]
    )
    def test_catalog_date_forms(self, record_date):
        match = score_candidate({"date": "1999"}, {"date": record_date})
        assert _verdicts(match)["date"].verdict == AGREED

    @pytest.mark.parametrize(
        "page_date, record_date", [("985", "[985]"), ("1350", "[ca. 1350]")]
    )
    def test_an_early_year_is_compared(self, page_date, record_date):
        match = score_candidate({"date": page_date}, {"date": record_date})
        assert _verdicts(match)["date"].verdict == AGREED

    def test_a_hebrew_year_in_digits_does_not_widen_the_range(self):
        """744 [1983 or 1984] spans two years, not the years from 744."""
        match = score_candidate({"date": "1500"}, {"date": "744 [1984]"})
        assert _verdicts(match)["date"].verdict == DISAGREED

    def test_off_by_one_is_partial(self):
        match = score_candidate({"date": "1998"}, {"date": "1999"})
        assert _verdicts(match)["date"].verdict == PARTIAL

    def test_further_off_disagrees(self):
        match = score_candidate({"date": "1990"}, {"date": "1999"})
        assert _verdicts(match)["date"].verdict == DISAGREED

    def test_gematria_record_date_against_gregorian_page(self, nli_record):
        match = score_candidate({"date": "1887"}, nli_record)
        assert _verdicts(match)["date"].verdict == AGREED

    def test_gematria_page_date_against_gregorian_record(self, lc_record):
        # 5767 ran from autumn 2006 to autumn 2007; the record says 2007.
        match = score_candidate({"date": 'תשס"ז'}, lc_record)
        assert _verdicts(match)["date"].verdict == AGREED

    def test_gematria_straddle_is_partial(self, nli_record):
        # Printed in the autumn of 1886, still 5647.
        match = score_candidate({"date": "1886"}, nli_record)
        assert _verdicts(match)["date"].verdict == PARTIAL

    def test_unparseable_date_is_not_compared(self, lc_record):
        match = score_candidate({"date": "n.d."}, lc_record)
        assert "date" not in _verdicts(match)


# ---------------------------------------------------------------------------
# Score
# ---------------------------------------------------------------------------

PAGE_FOR_LC = {
    "title": "איש ההלכה",
    "subtitle": "מסה פילוסופי",
    "author": "יוסף דב סולובייצ'יק",
    "publisher": "Sefer Press",
    "place": "Jerusalem",
    "date": "2007",
    "title_romanized": "Halakhic man",
    "author_romanized": "Joseph Dov Soloveitchik",
    "edition": "First edition",
}


class TestScore:
    @pytest.fixture
    def lc_record(self, lc_record):
        return {**lc_record, "edition": ["First edition."]}

    def test_full_agreement_scores_one(self, lc_record):
        match = score_candidate(PAGE_FOR_LC, lc_record)
        assert match.score == 1.0
        assert match.agreed == (
            "title",
            "author",
            "date",
            "publisher",
            "edition",
            "place",
        )

    def test_nothing_comparable_scores_zero(self, dnb_record):
        match = score_candidate({"title": "איש ההלכה"}, dnb_record)
        assert match.score == 0.0
        assert match.verdicts == ()

    def test_empty_metadata_scores_zero(self, lc_record):
        match = score_candidate({}, lc_record)
        assert match.score == 0.0
        assert match.verdicts == ()

    def test_score_stays_within_unit_interval(self, lc_record, nli_record):
        for page in (PAGE_FOR_LC, {"title": "ספר תהלים", "date": "1700"}):
            for record in (lc_record, nli_record):
                assert 0.0 <= score_candidate(page, record).score <= 1.0

    def test_verdicts_follow_weight_order(self, lc_record):
        match = score_candidate(PAGE_FOR_LC, lc_record)
        assert [v.field for v in match.verdicts] == list(WEIGHTS)

    def test_sparse_record_is_not_punished_for_omissions(self, lc_record):
        # A title-only record that agrees on the title beats a full
        # record that disagrees on the rest.
        sparse = parse_record(
            marc_fixtures._record_with_245(
                '    <subfield code="a">איש ההלכה /</subfield>'
            )
        )
        page = dict(PAGE_FOR_LC, publisher="Mosad", place="Tel Aviv")
        page["date"] = "1990"
        assert (
            score_candidate(page, sparse).score
            > score_candidate(page, lc_record).score
        )

    def test_more_agreeing_fields_break_a_tie(self, lc_record):
        sparse = parse_record(
            marc_fixtures._record_with_245(
                '    <subfield code="a">איש ההלכה /</subfield>'
            )
        )
        full = score_candidate(PAGE_FOR_LC, lc_record)
        only_title = score_candidate(PAGE_FOR_LC, sparse)
        assert full.score > only_title.score
        assert only_title.score > 0.9

    def test_only_the_publisher_agrees(self, lc_record):
        page = {
            "title": "ספר תהלים",
            "author": "דוד המלך",
            "publisher": "Sefer Press",
            "place": "Tel Aviv",
            "date": "1990",
        }
        match = score_candidate(page, lc_record)
        verdicts = _verdicts(match)
        assert verdicts["publisher"].verdict == AGREED
        assert verdicts["title"].verdict == DISAGREED
        assert verdicts["author"].verdict == DISAGREED
        assert verdicts["place"].verdict == DISAGREED
        assert verdicts["date"].verdict == DISAGREED
        assert match.agreed == ("publisher",)
        assert match.score < 0.2

    def test_percent_is_a_whole_number(self, lc_record):
        match = score_candidate({"title": "איש ההלכה"}, lc_record)
        assert match.percent == 96

    def test_metadata_values_may_be_none_or_blank(self, lc_record):
        page = {key: None for key in PAGE_FOR_LC}
        page["title"] = ""
        page["title_romanized"] = "Halakhic man"
        match = score_candidate(page, lc_record)
        assert _verdicts(match)["title"].verdict == AGREED

    def test_record_values_may_be_none(self):
        record = {
            "title": "איש ההלכה",
            "title_romanized": None,
            "authors": [],
            "publishers": [],
            "place": None,
            "date": None,
        }
        match = score_candidate(PAGE_FOR_LC, record)
        assert [v.field for v in match.verdicts] == ["title"]


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------


class TestRankCandidates:
    def test_orders_across_catalogs(self, lc_record, nli_record):
        nli = dict(nli_record, source_catalog="NLI")
        lc = dict(lc_record, source_catalog="LC")
        ranked = rank_candidates(PAGE_FOR_LC, [nli, lc])
        assert [c["source_catalog"] for c, _ in ranked] == ["LC", "NLI"]
        assert ranked[0][1].score > ranked[1][1].score

    def test_ties_keep_arrival_order(self, lc_record):
        first = dict(lc_record, source_catalog="NLI")
        second = dict(lc_record, source_catalog="LC")
        ranked = rank_candidates(PAGE_FOR_LC, [first, second])
        assert [c["source_catalog"] for c, _ in ranked] == ["NLI", "LC"]

    def test_empty(self):
        assert rank_candidates(PAGE_FOR_LC, []) == []


# ---------------------------------------------------------------------------
# The view orders the table by score
# ---------------------------------------------------------------------------


@pytest.fixture()
def client_logged_in(client, db):
    user = User.objects.create_user(username="reader", password="pw")
    client.force_login(user)
    return client


def _search(client, metadata, scan_id=None):
    if scan_id is None:
        scan_id = scan_with(scan_type="ocr", ocr_output=metadata).pk
    payload = {"action": "search", "scan_id": scan_id, **metadata}
    return client.post("/ingest/upload-title/", payload)


def _row_order(html: str, *needles: str) -> list[str]:
    return sorted(needles, key=html.index)


@pytest.mark.django_db
class TestSearchOrdersCandidatesByScore:
    """The table used to list NLI first, then LC, whatever the page said."""

    def test_lc_match_outranks_nli_miss(
        self, client_logged_in, lc_record, nli_record
    ):
        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(records=[nli_record]),
                "LC": CascadeResult(records=[lc_record]),
            }
            response = _search(client_logged_in, PAGE_FOR_LC)

        html = response.content.decode()
        assert _row_order(html, "Halakhic man", "מאה שערים") == [
            "Halakhic man",
            "מאה שערים",
        ]

    def test_the_closest_are_kept_and_the_rest_counted(
        self, client_logged_in, lc_record, nli_record
    ):
        others = [{**nli_record, "isbn": str(number)} for number in range(30)]
        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(records=others),
                "LC": CascadeResult(records=[lc_record]),
            }
            response = _search(client_logged_in, PAGE_FOR_LC)

        found = ScanResult.objects.get().candidate_records
        assert len(found) == MOST_FOUND
        assert found[0]["source_catalog"] == "LC"
        assert b"These are the closest of 31." in response.content

    def test_stored_candidates_follow_the_same_order(
        self, client_logged_in, lc_record, nli_record
    ):
        # ``candidate_index`` on the way back through confirm has to name
        # the row the user saw, so what is stored is what was shown.
        user = User.objects.get(username="reader")
        scan = ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output=PAGE_FOR_LC,
            scanned_by=user,
        )
        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(records=[nli_record]),
                "LC": CascadeResult(records=[lc_record]),
            }
            _search(client_logged_in, PAGE_FOR_LC, scan_id=scan.pk)

        scan.refresh_from_db()
        assert [c["source_catalog"] for c in scan.candidate_records] == [
            "LC",
            "NLI",
        ]

    def test_each_row_says_which_fields_agreed(
        self, client_logged_in, lc_record
    ):
        page = dict(PAGE_FOR_LC, date="1990")
        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(records=[]),
                "LC": CascadeResult(records=[lc_record]),
            }
            response = _search(client_logged_in, page)

        text = " ".join(strip_tags(response.content.decode()).split())
        assert "% like the title page: " in text
        assert "title" in text.split("like the title page: ")[1].split(";")[0]
        assert "date differs" in text

    def test_an_isbn_lookup_compares_with_no_title_page(
        self, client_logged_in, lc_record
    ):
        with patch("ingest.views.isbn_lookup") as mock_lookup:
            mock_lookup.return_value = answers(
                {
                    "NLI": [],
                    "LC": [lc_record],
                    "DNB": [],
                }
            )
            response = client_logged_in.post(
                "/ingest/isbn-lookup/", {"isbn": "9789650716745"}
            )

        assert "like the title page" not in response.content.decode()
