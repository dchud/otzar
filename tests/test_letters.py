"""What counts as a letter when two pieces of text are compared."""

import pytest

from catalog.letters import (
    after_apostrophes,
    as_written,
    closed_up,
    pieces,
    spellings,
    words,
)


@pytest.mark.parametrize(
    "text, read",
    [
        ("Ḥayim", ["hayim"]),
        ("Erets Yiśraʼel", ["erets", "yisrael"]),
        ("Erets Yisra'el", ["erets", "yisrael"]),
        ("Yisra´el", ["yisrael"]),
        ("ʿAlāʾ", ["ala"]),
        ("T︠S︡ion", ["tsion"]),
        ("Łódź", ["lodz"]),
        ("Straße", ["strasse"]),
        ("בְּרֵאשִׁית", ["בראשית"]),
        ("ייִדישע", ["יידישע"]),
        ("ײַדישע", ["יידישע"]),
        ("װעלט", ["וועלט"]),
        ("רמב״ם", ["רמבם"]),
        ('רמב"ם', ["רמבם"]),
        ("ר׳ עקיבא", ["ר", "עקיבא"]),
        ("שלו\u200fם", ["שלום"]),
        ("W[iener] S[tudien]", ["wiener", "studien"]),
        ('"Zion"', ["zion"]),
    ],
)
def test_marks_inside_a_word_do_not_count(text, read):
    assert words(text) == read


@pytest.mark.parametrize(
    "text, read",
    [
        ("Levi,Judah", ["levi", "judah"]),
        ("1996/5756", ["1996", "5756"]),
        ("7 1/2 %", ["7", "1", "2"]),
        ("Zion=Ihûd", ["zion", "ihud"]),
        ("one\ntwo\x00three", ["one", "two", "three"]),
        ("<>", []),
        ("", []),
        (None, []),
    ],
)
def test_anything_else_separates_words(text, read):
    assert words(text) == read


@pytest.mark.parametrize(
    "text, apart, as_one",
    [
        ("ha-Leṿi", ["ha", "levi"], ["halevi"]),
        ("le-ʻolam", ["le", "olam"], ["leolam"]),
        ("בֵּית־מדרש", ["בית", "מדרש"], ["ביתמדרש"]),
        ("U.S.A.", ["u", "s", "a"], ["usa"]),
        (
            "978-0-8276-0942-6",
            ["978", "0", "8276", "0942", "6"],
            ["9780827609426"],
        ),
    ],
)
def test_tied_words_are_read_apart_and_closed_up(text, apart, as_one):
    assert words(text) == apart
    assert closed_up(text) == as_one
    assert pieces(text) == [apart]


@pytest.mark.parametrize(
    "text",
    ["Jews--History", "Jews -- History", "Jews - History", "-Jews History-"],
)
def test_a_hyphen_between_spaces_or_hyphens_ties_nothing(text):
    assert closed_up(text) == ["jews", "history"]
    assert pieces(text) == [["jews"], ["history"]]


def test_spellings_begin_with_the_name_as_written():
    assert spellings("Yehudah ha-Leṿi") == [
        "yehudah ha levi",
        "yehudah halevi",
    ]
    assert spellings("Yehudah") == ["yehudah"]
    assert spellings("--") == []


@pytest.mark.parametrize(
    "text, found",
    [
        ("Histoire d'Israël", ["israel"]),
        ("L’Université", ["universite"]),
        ("dell'ebraismo", ["ebraismo"]),
        ("Women's", []),
        ("'Ivrit", []),
        ("Yiśraʼel", []),
        ("צ'לנוב", []),
    ],
)
def test_what_follows_an_apostrophe(text, found):
    assert after_apostrophes(text) == found


@pytest.mark.parametrize(
    "text, written",
    [
        ("Ḥayim, 1923.", [("Ḥayim", ["Ḥayim"]), ("1923", ["1923"])]),
        (
            "Yehudah ha-Leṿi",
            [("Yehudah", ["Yehudah"]), ("ha-Leṿi", ["ha", "Leṿi"])],
        ),
        (
            "“Erets Yiśraʼel”",
            [("Erets", ["Erets"]), ("Yiśraʼel", ["Yiśraʼel"])],
        ),
        ('[רמב"ם]', [('רמב"ם', ['רמב"ם'])]),
        (
            "Torah - commentary",
            [("Torah", ["Torah"]), ("commentary", ["commentary"])],
        ),
        ("?!", []),
        ("", []),
        (None, []),
    ],
)
def test_words_as_they_are_written(text, written):
    assert as_written(text) == written
    assert len(as_written(text)) == len(pieces(text))


@pytest.mark.parametrize(
    "text, read, written",
    [
        (
            "2½ Zemirot",
            [["21"], ["2"], ["zemirot"]],
            [("2½", ["2½"]), ("½", ["½"]), ("Zemirot", ["Zemirot"])],
        ),
        ("20℃", [["20"], ["c"]], [("20", ["20"]), ("℃", ["℃"])]),
        (
            "x㏂y",
            [["xa", "m", "y"]],
            [("x㏂y", ["x㏂", "㏂", "y"])],
        ),
    ],
)
def test_a_character_read_as_more_than_one_word_is_written_in_each(
    text, read, written
):
    assert pieces(text) == read
    assert as_written(text) == written


@pytest.mark.parametrize(
    "text", ["Ḳovets…shel ha-Leṿi", "Ḳovets...shel ha-Leṿi"]
)
def test_an_ellipsis_ties_nothing(text):
    assert pieces(text) == [["kovets"], ["shel"], ["ha", "levi"]]
    assert as_written(text) == [
        ("Ḳovets", ["Ḳovets"]),
        ("shel", ["shel"]),
        ("ha-Leṿi", ["ha", "Leṿi"]),
    ]
