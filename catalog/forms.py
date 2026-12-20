from django import forms

from catalog.marc_languages import MARC_LANGUAGES
from catalog.relators import (
    CHOICES,
    SEPARATOR,
    parse_roles,
    role_names,
)


def refuse_unlisted_language(code, already=""):
    """Accept a language on the MARC list, or the one the record has."""
    if code and code not in MARC_LANGUAGES and code != already:
        raise forms.ValidationError(
            f"“{code}” is not on the list of languages. Choose one that is, "
            "or leave it blank."
        )


def refuse_unlisted_roles(roles, already=()):
    """Accept the roles on the MARC list, and any the record already has.

    A catalog may have given a role in words that match no code. That
    one can stay or be removed, but no other can be made up.
    """
    unlisted = [
        role for role in roles if role not in CHOICES and role not in already
    ]
    if unlisted:
        names = ", ".join(f"“{role}”" for role in unlisted)
        raise forms.ValidationError(
            f"{names} is not on the list of roles. Choose one that is, or "
            "leave the role out."
        )


class RolesField(forms.CharField):
    """A person's roles, typed and shown in English: "editor; translator".

    The value is the list of relator codes a Contribution stores.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault(
            "help_text",
            f"In English, with a semicolon between: editor{SEPARATOR} "
            "translator.",
        )
        super().__init__(**kwargs)

    def to_python(self, value):
        return parse_roles(super().to_python(value))

    def prepare_value(self, value):
        if isinstance(value, list):
            return role_names(value, f"{SEPARATOR} ")
        return value

    def has_changed(self, initial, data):
        return self.to_python(data) != (initial or [])
