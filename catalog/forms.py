import re
from typing import ClassVar

from django import forms
from django.db import transaction
from django.template.defaultfilters import pluralize
from django.utils.html import format_html

from catalog import sounds
from catalog.marc_languages import MARC_LANGUAGES
from catalog.models import Location, Record, SpellingGroup
from catalog.relators import (
    CHOICES,
    SEPARATOR,
    parse_roles,
    role_names,
)
from catalog.templatetags.bidi import bdi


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


class SpellingGroupForm(forms.ModelForm):
    """A group of spellings, typed one to a line."""

    # A comma between two spellings means what a new line does.
    _BETWEEN_RE = re.compile(r"[\n,;]")

    class Meta:
        model = SpellingGroup
        fields = ("spellings", "kind", "is_on", "note")
        labels: ClassVar[dict] = {"is_on": "On"}
        widgets: ClassVar[dict] = {
            "spellings": forms.Textarea(
                attrs={"rows": 7, "cols": 30, "dir": "auto"}
            ),
            "note": forms.TextInput(attrs={"size": 60}),
        }
        help_texts: ClassVar[dict] = {
            "spellings": (
                "One to a line. For example:<br>Shabbat<br>Shabbos<br>Sabbath"
            ),
            "kind": (
                "To help you sort the list. It makes no difference to a "
                "search."
            ),
            "is_on": "Untick it to stop using the group and still keep it.",
            "note": "For yourself, such as why the group is here.",
        }

    def clean_spellings(self):
        """The spellings without blank lines, stray spaces or repeats."""
        lines = {}
        for line in self._BETWEEN_RE.split(self.cleaned_data["spellings"]):
            line = " ".join(line.split())
            if line:
                lines.setdefault(line.casefold(), line)
        lines = list(lines.values())
        for line in lines:
            if not sounds.place(line):
                raise forms.ValidationError(
                    f"“{line}” is not one word. A group joins single words, "
                    "so put one word on each line."
                )
        if len(lines) < 2:
            raise forms.ValidationError(
                "Give two spellings or more, one to a line. A group of one "
                "joins nothing."
            )
        return "\n".join(lines)


class ShelfChoiceField(forms.ModelChoiceField):
    """Shelves to choose one of, each with how many records it has.

    The name is isolated from the count, so that a name in Hebrew does
    not take the bracket and the number after it into its own direction.
    """

    def label_from_instance(self, shelf):
        count = shelf.records.count()
        return format_html(
            "{} ({} record{})", bdi(shelf.label), count, pluralize(count)
        )


class MergeShelvesForm(forms.Form):
    """The one name that several shelves are to have."""

    keep = ShelfChoiceField(
        queryset=None,
        empty_label=None,
        widget=forms.RadioSelect(attrs={"class": "radiolist"}),
    )
    name = forms.CharField(
        label="Or a new name",
        max_length=Location._meta.get_field("label").max_length,
        required=False,
        widget=forms.TextInput(attrs={"class": "vTextField"}),
    )

    def __init__(self, *args, shelves, **kwargs):
        super().__init__(*args, **kwargs)
        self.shelves = shelves
        self.fields["keep"].queryset = shelves
        self.fields["keep"].initial = shelves[0]

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        others = Location.objects.exclude(
            pk__in=[shelf.pk for shelf in self.shelves]
        )
        if others.filter(label=name).exists():
            raise forms.ValidationError(
                f"There is another shelf called “{name}”. Go back and select "
                "it with these."
            )
        return name

    def clean(self):
        """A new name that one of the shelves has is a choice of it."""
        data = super().clean()
        for shelf in self.shelves:
            if shelf.label == data.get("name"):
                data["keep"] = shelf
        return data

    @transaction.atomic
    def merge(self):
        """Put every record on the shelf kept, and remove the others."""
        kept = self.cleaned_data["keep"]
        others = [shelf.pk for shelf in self.shelves if shelf != kept]
        kept.records.add(*Record.objects.filter(locations__in=others))
        Location.objects.filter(pk__in=others).delete()
        if name := self.cleaned_data["name"]:
            kept.label = name
            kept.save()
        return kept
