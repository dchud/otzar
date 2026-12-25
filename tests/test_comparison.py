"""Which candidates look like one book, and what they disagree on."""

import pytest

from ingest.comparison import differences, same_book
from tests.candidates import published_by


def _book(**fields):
    return {"title": "Halakhic man", "date": "1983", **fields}


def _differ(field, a, b):
    return differences([_book(**{field: a}), _book(**{field: b})])


class TestDifferences:
    @pytest.mark.parametrize(
        "field,a,b,name",
        [
            ("date", "1983", "c1984", "year"),
            ("edition", ["1st ed."], ["2nd ed."], "edition"),
            ("edition", ["First edition"], ["2nd ed."], "edition"),
            ("edition", ["מהדורה ראשונה"], ["מהדורה שניה"], "edition"),
            ("edition", ["מהדורה א"], ["מהדורה ב"], "edition"),
            (
                "publishers",
                [published_by("Schocken")],
                [published_by("Beacon Press")],
                "publisher",
            ),
            (
                "physical_description",
                ["5 v. ; 26 cm"],
                ["2 volumes ; 26 cm"],
                "number of volumes",
            ),
            ("physical_description", ["320 p."], ["168 p."], "pages"),
            (
                "physical_description",
                ["320 p. ; 19 cm"],
                ["320 p. ; 26 cm"],
                "size",
            ),
            ("volume_part_number", "vol. 1", "vol. 2", "volume"),
        ],
    )
    def test_a_fact_both_give_and_disagree_on(self, field, a, b, name):
        assert _differ(field, a, b) == [name]

    @pytest.mark.parametrize(
        "field,a,b",
        [
            # The same fact, put differently.
            ("date", "1983", "[c1983]"),
            ("date", 'תשמ"ג', "1983"),
            ("edition", ["2nd ed."], ["Second edition"]),
            ("edition", ["מהדורה שניה"], ["2nd ed."]),
            (
                "publishers",
                [published_by("Beacon Press")],
                [published_by("Beacon")],
            ),
            ("physical_description", ["2 v. ; 26 cm"], ["2 Bde. ; 26 cm"]),
            ("physical_description", ["320 p. ; 23 cm"], ["320 p. ; 24 cm"]),
            ("volume_part_number", "Vol. 2", "2"),
            # One gives more of it.
            ("date", "1983", "1983, c1979"),
            ("physical_description", ["320 p."], ["xv, 320 p."]),
            # One does not give it, or not in a form to compare.
            ("date", "1983", ""),
            ("edition", ["2nd ed."], []),
            ("edition", ["Rev. ed."], ["Sapirstein ed."]),
            ("physical_description", ["5 v."], ["v. <1-3 >"]),
            ("physical_description", ["5 v."], ["320 p."]),
            # In another script.
            (
                "publishers",
                [published_by("מוסד ביאליק")],
                [published_by("Mosad Byaliḳ")],
            ),
        ],
    )
    def test_no_disagreement(self, field, a, b):
        assert _differ(field, a, b) == []

    def test_two_that_differ_are_enough(self):
        books = [_book(date="1983"), _book(), _book(date="1990")]
        assert differences(books) == ["year"]

    def test_one_alone_differs_from_nothing(self):
        assert differences([_book()]) == []


class TestSameBook:
    def test_by_an_isbn_in_either_length(self):
        assert same_book(
            [
                _book(isbn="0812094689"),
                {"title": "Something else"},
                {"title": "501 verbs", "isbn": "9780812094688"},
            ]
        ) == [[0, 2], [1]]

    def test_by_title_and_year(self):
        assert same_book([_book(), _book(date="c1983")]) == [[0, 1]]

    @pytest.mark.parametrize("year", ["1350", "[985]"])
    def test_by_title_and_an_early_year(self, year):
        assert same_book([_book(date=year), _book(date=f"{year}.")]) == [
            [0, 1]
        ]

    def test_a_hebrew_year_in_digits_is_no_year_to_share(self):
        """Without its thousands, 744 is the year 5744, which is 1983
        or 1984, and no catalog's 744 is the year 744."""
        assert same_book(
            [_book(date="744 [1983 or 1984]"), _book(date="[744]")]
        ) == [[0], [1]]

    @pytest.mark.parametrize(
        "other",
        [
            _book(date="1990"),
            _book(date=""),
            _book(title="The lonely man of faith"),
        ],
    )
    def test_a_title_or_a_year_alone_is_not_enough(self, other):
        assert same_book([_book(), other]) == [[0], [1]]

    def test_two_volumes_of_one_set_are_two_books(self):
        assert same_book(
            [_book(volume_part_number="1"), _book(volume_part_number="2")]
        ) == [[0], [1]]

    def test_one_that_is_like_two_others_joins_them(self):
        """The first and the last share nothing with each other."""
        assert same_book(
            [
                {"title": "Verbs", "isbn": "0812094689"},
                _book(isbn="0812094689"),
                _book(),
            ]
        ) == [[0, 1, 2]]
