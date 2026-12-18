from typing import ClassVar

from django import forms

from catalog.forms import RolesField
from catalog.models import Record

INPUT_CLASSES = "input w-full"

INPUT_NARROW = INPUT_CLASSES.replace("w-full", "w-full sm:w-32")


class RecordForm(forms.ModelForm):
    """Form for manual entry and editing of bibliographic records."""

    author_name = forms.CharField(max_length=500, required=False)
    author_name_romanized = forms.CharField(max_length=500, required=False)
    author_roles = RolesField()
    publisher_name = forms.CharField(max_length=500, required=False)
    publisher_place = forms.CharField(max_length=255, required=False)
    location_label = forms.CharField(
        max_length=255,
        required=False,
        help_text="Physical location (e.g. Floor 1, Room B, Shelf 4a)",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A year is known to the year unless the form says otherwise.
        self.fields["date_of_publication_precision"].required = False

    def clean_date_of_publication_precision(self):
        return (
            self.cleaned_data["date_of_publication_precision"] or Record.YEAR
        )

    class Meta:
        model = Record
        fields: ClassVar[list[str]] = [
            "title",
            "title_romanized",
            "subtitle",
            "date_of_publication",
            "date_of_publication_precision",
            "date_of_publication_display",
            "place_of_publication",
            "publication_statement",
            "edition",
            "physical_description",
            "summary",
            "catalog_notes",
            "language",
            "notes",
            "provenance",
            "bookplate_text",
            "dedication_text",
            "stamp_text",
        ]
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "title": forms.TextInput(
                attrs={"class": INPUT_CLASSES, "dir": "auto"}
            ),
            "title_romanized": forms.TextInput(attrs={"class": INPUT_CLASSES}),
            "subtitle": forms.TextInput(
                attrs={"class": INPUT_CLASSES, "dir": "auto"}
            ),
            "date_of_publication": forms.NumberInput(
                attrs={"class": INPUT_NARROW}
            ),
            "date_of_publication_precision": forms.Select(
                attrs={"class": INPUT_CLASSES}
            ),
            "date_of_publication_display": forms.TextInput(
                attrs={
                    "class": INPUT_CLASSES,
                    "dir": "auto",
                    "placeholder": "e.g. [ca. 1850]",
                }
            ),
            "place_of_publication": forms.TextInput(
                attrs={"class": INPUT_CLASSES, "dir": "auto"}
            ),
            "publication_statement": forms.TextInput(
                attrs={"class": INPUT_CLASSES, "dir": "auto"}
            ),
            # One statement to a line, and there is seldom a second.
            "edition": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 1, "dir": "auto"}
            ),
            "physical_description": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 1, "dir": "auto"}
            ),
            "summary": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 4, "dir": "auto"}
            ),
            "catalog_notes": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 4, "dir": "auto"}
            ),
            "language": forms.HiddenInput(),
            "notes": forms.Textarea(attrs={"class": INPUT_CLASSES, "rows": 3}),
            "provenance": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 3, "dir": "auto"}
            ),
            # Transcriptions, so they take the item's own direction.
            # Two rows for a bookplate and a stamp, which are a line or
            # two each; three for a dedication, which runs longer.
            "bookplate_text": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 2, "dir": "auto"}
            ),
            "dedication_text": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 3, "dir": "auto"}
            ),
            "stamp_text": forms.Textarea(
                attrs={"class": INPUT_CLASSES, "rows": 2, "dir": "auto"}
            ),
        }
