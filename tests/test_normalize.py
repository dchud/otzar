"""What is asked of a catalog for a year, a publisher and a set."""

import pytest

from sources.normalize import (
    in_gregorian,
    page_years,
    publisher_words,
    set_title,
)


class TestTheYearsOnAPage:
    @pytest.mark.parametrize(
        "printed",
        [
            'תש"ע',
            "תש״ע",
            "ה'תש\"ע",
            'שנת תש"ע לפ"ק',
            "תשע",
            "שנת תשע",
            "5770",
        ],
    )
    def test_a_hebrew_year_is_either_of_two(self, printed):
        assert page_years(printed) == {2009, 2010}
        assert in_gregorian(printed) == "2009 or 2010"

    @pytest.mark.parametrize(
        "printed", ["2010", 'תש"ע 2010', "תש״ע (2010)", "c2010"]
    )
    def test_a_gregorian_year_settles_which(self, printed):
        assert page_years(printed) == {2010}
        assert in_gregorian(printed) == ""

    def test_letters_can_be_out_of_order(self):
        # 5672 and 5744 are written so as not to spell "evil" and
        # "destruction".
        assert page_years('תער"ב') == page_years('תרע"ב') == {1911, 1912}
        assert page_years('תשד"מ') == {1983, 1984}

    @pytest.mark.parametrize(
        "written, years",
        [
            ("ה'א", {1240, 1241}),
            ("ד'תתק\"ץ", {1229, 1230}),
            ("ד׳תש״ס", {999, 1000}),
            ("ד'ת\"ק", {739, 740}),
        ],
    )
    def test_a_year_before_printing_is_read_from_its_thousands(
        self, written, years
    ):
        assert page_years(written) == years

    @pytest.mark.parametrize(
        "printed, years", [("985", {985}), ("[1350?]", {1350})]
    )
    def test_an_early_gregorian_year_is_the_year(self, printed, years):
        assert page_years(printed) == years
        assert in_gregorian(printed) == ""

    def test_a_day_beside_the_year_is_not_a_year(self):
        assert page_years("1 June 1999") == {1999}

    @pytest.mark.parametrize(
        "printed", [None, "", "שנת", "לפ״ק", "ירושלים", "ד'ב'ר'"]
    )
    def test_a_word_is_not_a_year(self, printed):
        assert page_years(printed) == frozenset()
        assert in_gregorian(printed) == ""


@pytest.mark.parametrize(
    "printed, asked_for",
    [
        ('הוצאת ח. וגשל בע"מ', "וגשל"),
        ("הוצאת ח. וגשל בע״מ", "וגשל"),
        ("ח' וגשל", "וגשל"),
        ("לשם ספרי איכות", "לשם איכות"),
        ("עוז והדר", "עוז והדר"),
        ("Mesorah Publications, Ltd.", "Mesorah"),
        ("הוצאת ספרים", "הוצאת ספרים"),
        ("Ltd.", ""),
        (None, ""),
    ],
)
def test_a_publisher_is_asked_for_by_the_words_that_tell_it(
    printed, asked_for
):
    assert publisher_words(printed) == asked_for


@pytest.mark.parametrize(
    "title, subtitle, whole",
    [
        ("מסכת מגילה מן תלמוד בבלי", "", "תלמוד בבלי"),
        ("מסכת מגילה", "", "תלמוד בבלי"),
        ("ברכות", "תלמוד בבלי", "תלמוד בבלי"),
        ("מסכת שקלים מן תלמוד ירושלמי", "", "תלמוד ירושלמי"),
        ("משניות מסכת ברכות", "", ""),
        ("משנה ברורה", None, ""),
        (None, None, ""),
    ],
)
def test_the_set_a_volume_belongs_to(title, subtitle, whole):
    assert set_title({"title": title, "subtitle": subtitle}) == whole
