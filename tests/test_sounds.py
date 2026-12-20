"""Which spellings the rule takes for one word, and which it does not."""

from itertools import combinations

import pytest

from catalog import sounds
from catalog.sounds import place, places, readings


@pytest.mark.parametrize(
    "spellings",
    [
        "Chaim Khayim Ḥayim Hayyim Haim Chajim",
        "Tsvat Tzvat Zvat",
        "Shalom Schalom",
        "Yosef Joseph Josef",
        "Kabala Kabbalah Cabala Qabala",
        "Torah Tora",
        "Leyb Leib",
        "Twersky Twerski Twerskii Tversky",
        "An-ski Ansky Anski",
        "Pesaḥ Pesach Pesakh",
        "Yitsḥaḳ Yitzchak Yitzkhak",
        "Nusḥaʼot Nuskhaot",
        "Deutsch Deutch",
        "Śimḥah Simchah Simkha",
        "ha-Leṿi Halevi",
        "ha-Shanah Hashana",
        "ספריה ספרייה",
        "תקוה תקווה",
    ],
)
def test_one_word_spelled_several_ways(spellings):
    words = spellings.split()
    assert len({place(word) for word in words}) == 1
    assert not place(words[0]).startswith(sounds.NO_KEY)


@pytest.mark.parametrize(
    "words",
    [
        # A plain h at the end is silent, and a ch is not.
        "Tanakh Tanah",
        "Noach Noah",
        "Pesach Pesah",
        # Differences that the list is for.
        "Shabbat Shabbos",
        "Moshe Moyshe",
        "Sefer Sofer",
        # A soft c is not a k.
        "Cecil Kekil",
        # Too short to tell.
        "Zvi Tzvi",
        "Ari Arih",
        "דוד דויד",
        # Two scripts.
        "Chaim חיים",
    ],
)
def test_words_the_rule_leaves_apart(words):
    for one, other in combinations(words.split(), 2):
        assert place(one) != place(other)


def test_a_word_without_a_key_stands_for_itself():
    assert place("Zvi") == "0zvi"
    assert place("1923") == "01923"
    assert place("мир") == "0мир"


@pytest.mark.parametrize("text", ["", "?!", "two words", None])
def test_what_is_not_one_word_has_no_place(text):
    assert place(text) == ""


def test_every_word_of_a_text_keeps_its_place():
    assert places("Ḥayim of 1923, ha-Leṿi") == [
        place("Chaim"),
        "0of",
        "01923",
        "0ha",
        place("Levi"),
    ]


def test_a_text_is_read_only_where_something_in_it_has_a_key():
    assert readings("of 1923") == []
    assert readings("ha-Leṿi") == ["0ha levi", "halevi"]


@pytest.mark.parametrize(
    "one, other, alike",
    [
        ("Bialistok", "Bialystok", True),
        ("Shabbat", "Shabbos", True),
        ("Sefer", "Sofer", True),
        ("נגונים", "ניגונים", True),
        ("Bialistok", "Vilna", False),
    ],
)
def test_an_outline_leaves_out_the_vowels(one, other, alike):
    same = sounds.outline(place(one)) == sounds.outline(place(other))
    assert same == alike
