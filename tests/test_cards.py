"""What a card says of a record found in another catalog."""

import pytest

from ingest.cards import lay_out, sources
from sources.score import FieldVerdict, Match
from tests.candidates import named, published_by

pytestmark = pytest.mark.django_db


def _book(**fields):
    return {
        "title": "Halakhic man",
        "authors": [named("Soloveitchik, Joseph Dov", "", "aut")],
        "publishers": [
            published_by("Jewish Publication Society", "Philadelphia")
        ],
        "place": "Philadelphia",
        "date": "1983",
        "physical_description": ["xv, 164 p. ; 24 cm"],
        "subjects": ["Jewish law -- Philosophy"],
        "language": "eng",
        "source_catalog": "LC",
        **fields,
    }


def _card(**fields):
    return lay_out([_book(**fields)]).cards[0]


def _lines(card):
    return ["".join(p.text for p in pieces) for pieces in card.statements]


def _marked(card):
    return [p.text for line in card.statements for p in line if p.differs]


class TestDescription:
    def test_it_is_in_the_order_of_a_catalog_card(self):
        card = _card(
            edition=["1st English ed."],
            series_title="Library of Jewish thought",
            series_volume="3",
        )
        assert _lines(card) == [
            "1st English ed",
            "Philadelphia : Jewish Publication Society, 1983",
            "xv, 164 p. ; 24 cm",
            "(Library of Jewish thought ; 3)",
            "In English",
        ]

    def test_what_the_record_lacks_leaves_no_empty_line(self):
        assert lay_out([{"title": "Halakhic man"}]).cards[0].statements == []

    def test_it_says_who_and_in_what_role(self):
        people = _card(
            authors=[
                named("Soloveitchik, Joseph Dov", "", "aut"),
                named("Kaplan, Lawrence", "", "trl"),
            ]
        ).people
        assert [(g.role, [a["name"] for a in g.authors]) for g in people] == [
            ("author", ["Soloveitchik, Joseph Dov"]),
            ("translator", ["Kaplan, Lawrence"]),
        ]


class TestWhatDiffers:
    def test_the_same_facts_are_marked_on_each_card(self):
        found = lay_out(
            [
                _book(),
                _book(physical_description=["xv, 182 p. ; 24 cm"]),
            ]
        )
        assert [_marked(card) for card in found.cards] == [
            ["xv, 164 p."],
            ["xv, 182 p."],
        ]
        assert found.groups[0].differs == "pages"

    def test_several_facts_read_as_a_sentence(self):
        found = lay_out(
            [
                _book(isbn="0812094689"),
                _book(isbn="0812094689", date="1991", edition=["2nd ed."]),
                _book(isbn="0812094689", edition=["1st ed."]),
            ]
        )
        assert found.groups[0].differs == "year and edition"

    def test_nothing_is_marked_on_a_card_by_itself(self):
        found = lay_out([_book(), _book(date="1991")])
        assert len(found.groups) == 2
        assert [_marked(card) for card in found.cards] == [[], []]

    def test_the_volume_is_marked(self):
        found = lay_out(
            [
                _book(isbn="0812094689", volume_part_number="1"),
                _book(isbn="0812094689", volume_part_number="2"),
            ]
        )
        assert all(card.volume_differs for card in found.cards)


class TestNotGiven:
    def test_what_every_record_should_have(self):
        assert _card().missing == ""
        assert _card(subjects=[], authors=[]).missing == "people and subjects"

    def test_what_another_record_for_the_book_has(self):
        with_more, with_less = lay_out(
            [
                _book(
                    title="איש ההלכה",
                    title_romanized="Ish ha-halakhah",
                    lccn="82023645",
                ),
                _book(title="איש ההלכה"),
            ]
        ).cards
        assert with_more.missing == ""
        assert with_less.missing == "romanized title and LCCN"


class TestNumbers:
    def _isbn(self, values, looked_up=""):
        candidate = _book(
            isbns=[{"value": v, "qualifier": q} for v, q in values]
        )
        (card,) = lay_out([candidate], isbn=looked_up).cards
        (number,) = card.numbers
        return number.value, number.more

    def test_the_isbn_looked_up_is_the_one_shown(self):
        values = [("0899060110", "(v. 1)"), ("0899060285", "(v. 3)")]
        assert self._isbn(values) == ("0899060110 (v. 1)", 1)
        assert self._isbn(values, "9780899060286") == ("0899060285 (v. 3)", 1)

    def test_one_number_in_both_lengths_is_one_book(self):
        values = [("0812094689", ""), ("9780812094688", "")]
        assert self._isbn(values) == ("0812094689", 0)

    def test_each_kind_has_its_label(self):
        card = _card(lccn=" 82023645 ", lc_classification="BM529 .S6")
        assert [(n.label, n.value) for n in card.numbers] == [
            ("Call number", "BM529 .S6"),
            ("LCCN", "82023645"),
        ]


class TestAgreementWithTheTitlePage:
    def _say(self, *verdicts):
        match = Match(score=0.8, verdicts=tuple(verdicts))
        return lay_out([_book()], [match]).cards[0].agreement

    def test_it_names_the_fields(self):
        assert (
            self._say(
                FieldVerdict("title", 1.0, "agreed"),
                FieldVerdict("author", 1.0, "agreed"),
                FieldVerdict("date", 0.0, "disagreed"),
                FieldVerdict("publisher", 0.5, "partial"),
            )
            == "title and author agree; publisher agrees in part; date differs"
        )

    def test_an_isbn_lookup_has_none(self):
        assert _card().agreement == ""


def test_the_catalogs_are_named_once_each():
    assert sources(
        [_book(), _book(date="1990"), _book(source_catalog="NLI", date="")]
    ) == ("the Library of Congress and the National Library of Israel")


def test_the_catalogs_are_named_in_the_order_they_were_found():
    """However the records are grouped: the first and the last are one
    book here."""
    found = [
        _book(source_catalog="NLI"),
        _book(title="Another book", source_catalog="LC"),
        _book(source_catalog="DNB"),
    ]
    assert [card.record.source_catalog for card in lay_out(found).cards] == [
        "NLI",
        "DNB",
        "LC",
    ]
    assert sources(found) == (
        "the National Library of Israel, the Library of Congress and the "
        "Deutsche Nationalbibliothek"
    )


def test_nothing_found_is_no_cards():
    for nothing in ([], None):
        assert lay_out(nothing).cards == []
