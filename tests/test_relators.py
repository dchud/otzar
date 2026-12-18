"""What each person did for a book, as MARC relator codes."""

import pytest

from catalog.relators import (
    OTHER_TERMS,
    RELATORS,
    parse_roles,
    read_roles,
    role_names,
)


class TestReadRoles:
    @pytest.mark.parametrize(
        ("terms", "codes", "roles"),
        [
            (["editor."], [], ["edt"]),
            (["Editor,"], [], ["edt"]),
            (["ed."], [], ["edt"]),
            (["עורך"], [], ["edt"]),
            (["מחבר", "דובר"], [], ["aut", "spk"]),
            (["photographer (expression)"], [], ["pht"]),
            (["author of afterword, colophon, etc"], [], ["aft"]),
            ([], ["trl"], ["trl"]),
            ([], ["http://id.loc.gov/vocabulary/relators/trl"], ["trl"]),
            ([], [], []),
        ],
    )
    def test_a_role_is_one_code_however_the_catalog_says_it(
        self, terms, codes, roles
    ):
        assert read_roles(terms, codes) == roles

    def test_the_code_is_read_and_not_the_words_beside_it(self):
        assert read_roles(["Verfasser"], ["aut"]) == ["aut"]

    def test_the_words_are_read_beside_the_code_for_other(self):
        assert read_roles(["Interviewter"], ["oth"]) == ["ive"]

    def test_other_by_itself_says_nothing(self):
        assert read_roles(["Sonstige"], ["oth"]) == []

    def test_a_word_with_no_code_is_kept_as_written(self):
        assert read_roles(["pianist."], []) == ["pianist"]

    def test_a_pointed_word_is_read_in_either_unicode_form(self):
        composed = "שר\ufb1fבער"
        assert read_roles([composed], []) == ["aut"]


class TestTypedRoles:
    def test_several_are_separated_by_semicolons(self):
        assert parse_roles("Editor; translator ;; pianist") == [
            "edt",
            "trl",
            "pianist",
        ]

    def test_what_is_shown_reads_back_as_what_was_stored(self):
        """Some names have commas in them, and one code is one role."""
        for code in RELATORS:
            assert parse_roles(role_names([code])) == [code]

    def test_nothing_typed_is_no_role(self):
        assert parse_roles("") == []


def test_every_other_term_has_a_code_on_the_list():
    assert set(OTHER_TERMS.values()) <= set(RELATORS)


def test_roles_are_shown_in_english():
    assert role_names(["edt", "pianist"]) == "editor, pianist"
    assert role_names(None) == ""
