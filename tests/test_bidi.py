import pytest

from catalog.templatetags.bidi import bdi, dir_attr, text_direction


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
        assert bdi("משנה תורה") == '<bdi dir="rtl">משנה תורה</bdi>'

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
