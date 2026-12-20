"""The order headings are listed in, and the letter each is under."""

import pytest

from catalog import filing, letters


def _in_order(*headings):
    return sorted(
        headings, key=lambda text: filing.sort_key(letters.words(text))
    )


@pytest.mark.parametrize(
    "heading,letter",
    [
        ("'45 Society", filing.NUMBERS),
        ("ʻAbbās", "A"),
        ("Éditions", "E"),
        ("Øster", "O"),
        ("שורש", "ש"),
        ("Москва", filing.OTHER),
        ("<>", filing.OTHER),
    ],
)
def test_the_letter_a_heading_is_under(heading, letter):
    assert filing.letter(letters.words(heading)) == letter


def test_case_accents_and_quotation_marks_do_not_move_a_heading():
    assert _in_order('"Zion"', "éditions", "Eden", "Edom") == [
        "Eden",
        "éditions",
        "Edom",
        '"Zion"',
    ]


def test_a_shorter_word_comes_before_a_longer_one_that_begins_with_it():
    assert _in_order("Newark", "New York", "New") == [
        "New",
        "New York",
        "Newark",
    ]


def test_initials_are_words_of_one_letter():
    assert _in_order("Naples", "N.Y.", "Nablus") == [
        "N.Y.",
        "Nablus",
        "Naples",
    ]


def test_numbers_are_in_order_of_size_and_before_letters():
    assert _in_order("A", "100 ideas", "20 questions", "3") == [
        "3",
        "20 questions",
        "100 ideas",
        "A",
    ]


def test_latin_then_hebrew_then_the_rest_then_nothing():
    assert _in_order("<>", "Москва", "תורה", "אבות", "Zohar") == [
        "Zohar",
        "אבות",
        "תורה",
        "Москва",
        "<>",
    ]
