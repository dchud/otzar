import pytest

from catalog.templatetags.bidi import (
    bdi,
    dir_attr,
    lang_attr,
    romanized_bdi,
    text_attrs,
    text_direction,
)


class TestTextDirection:
    """The direction comes from the first strong character, the rule
    the Unicode bidirectional algorithm applies to a paragraph and a
    browser applies to dir="auto"."""

    @pytest.mark.parametrize(
        "text",
        [
            "משנה תורה",
            "السياسة في الحرب",  # Arabic letters are AL, not R
            "ܟܬܒܐ",  # Syriac
            "101 תוכנות ויותר : shareware",  # digits are not strong
            "[ירושלים]",
            "\u200f[1995]",  # a right-to-left mark is strong
        ],
    )
    def test_right_to_left(self, text):
        assert text_direction(text) == "rtl"

    @pytest.mark.parametrize(
        "text",
        [
            "Mishneh Torah",
            "The משנה תורה commentary",
            "ʻIvrit",  # ALA-LC ayn is a letter, left to right
            "Ḳitos",
        ],
    )
    def test_left_to_right(self, text):
        assert text_direction(text) == "ltr"

    @pytest.mark.parametrize("text", ["1995", "[1995]", "2 : 3", "", None])
    def test_no_strong_character(self, text):
        assert text_direction(text) == ""

    def test_embedding_controls_are_not_strong(self):
        # U+202A LEFT-TO-RIGHT EMBEDDING arrives in some catalogs'
        # data; it is not a letter and decides nothing.
        assert text_direction("\u202a\u202aניגוני חב״ד") == "rtl"


class TestDirAttr:
    def test_hebrew(self):
        assert dir_attr("משנה תורה") == ' dir="rtl"'

    def test_arabic(self):
        assert dir_attr("صدای صلح و عشق") == ' dir="rtl"'

    def test_latin(self):
        assert dir_attr("Mishneh Torah") == ' dir="ltr"'

    def test_no_strong_character_leaves_the_context_alone(self):
        assert dir_attr("1995") == ""

    def test_empty(self):
        assert dir_attr("") == ""
        assert dir_attr(None) == ""


class TestBdi:
    def test_isolates_with_the_direction(self):
        assert bdi("משנה תורה") == ('<bdi dir="rtl" lang="he">משנה תורה</bdi>')

    def test_latin(self):
        assert bdi("Weber, Max") == '<bdi dir="ltr">Weber, Max</bdi>'

    def test_no_strong_character_is_still_isolated(self):
        assert bdi("[1995]") == "<bdi>[1995]</bdi>"

    def test_escapes_the_value(self):
        assert bdi("<b>x</b>") == '<bdi dir="ltr">&lt;b&gt;x&lt;/b&gt;</bdi>'

    def test_empty_or_missing_renders_nothing(self):
        assert bdi("") == ""
        assert bdi(None) == ""

    def test_not_a_string(self):
        assert bdi(2012) == "<bdi>2012</bdi>"

    def test_takes_the_language_of_its_record(self):
        assert bdi("Hanser", "ger") == '<bdi dir="ltr" lang="de">Hanser</bdi>'


class TestTextAttrs:
    def test_both(self):
        assert text_attrs("Der Zauberberg", "ger") == ' dir="ltr" lang="de"'

    def test_a_language_nothing_tells_is_left_out(self):
        assert text_attrs("Weber, Max") == ' dir="ltr"'

    def test_nothing_to_mark(self):
        assert text_attrs("1984", "eng") == ""
        assert text_attrs("", "heb") == ""
        assert text_attrs(None, "heb") == ""

    def test_the_language_alone(self):
        assert lang_attr("הערה") == ' lang="he"'


class TestRomanizedBdi:
    """A name carries no language of its own, so its romanized form is
    in the one the name is written in."""

    def test_a_hebrew_name(self):
        assert romanized_bdi("Ḳitos", "קיטוס") == (
            '<bdi dir="ltr" lang="he-Latn">Ḳitos</bdi>'
        )

    def test_a_name_in_latin_letters(self):
        assert romanized_bdi("Weber", "Weber, M.") == (
            '<bdi dir="ltr">Weber</bdi>'
        )

    def test_a_form_that_is_not_romanized(self):
        assert romanized_bdi("קיטוס", "קיטוס") == (
            '<bdi dir="rtl" lang="he">קיטוס</bdi>'
        )

    def test_missing(self):
        assert romanized_bdi("", "קיטוס") == ""
