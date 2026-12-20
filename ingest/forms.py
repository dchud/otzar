import json
from typing import ClassVar

from django import forms

from catalog.forms import refuse_unlisted_language, refuse_unlisted_roles
from catalog.language_codes import language_name
from catalog.models import Author, Location, Publisher, Record, Subject
from catalog.relators import role_names, unique
from catalog.utils import filed_under

INPUT_CLASSES = "input w-full"

INPUT_NARROW = INPUT_CLASSES.replace("w-full", "w-full sm:w-32")


LABEL_COLUMNS = {
    Author: "name",
    Publisher: "name",
    Subject: "heading",
    Location: "label",
}


class PickedField(forms.Field):
    """What one of the form's pickers holds, posted as a JSON list.

    Each item has a ``label``, and the ``value`` of the thing it names
    if the catalog already has it.
    """

    # The page's picker keeps the value up to date as it changes.
    widget = forms.HiddenInput({":value": "JSON.stringify(items)"})

    def __init__(self, model, **kwargs):
        kwargs.setdefault("required", False)
        super().__init__(**kwargs)
        self.model = model
        self.column = LABEL_COLUMNS[model]

    def prepare_value(self, value):
        return value if isinstance(value, str) else json.dumps(value or [])

    def to_python(self, value):
        try:
            items = [self.read(item) for item in json.loads(value or "[]")]
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise forms.ValidationError("This could not be read.") from error
        longest = self.model._meta.get_field(self.column).max_length
        for item in items:
            if len(item["label"]) > longest:
                raise forms.ValidationError(
                    f"Use at most {longest} characters for a name."
                )
        return [item for item in items if item["label"]]

    def read(self, item):
        """One item as posted, with nothing in it but what is used."""
        value = item.get("value")
        return {
            "value": None if value is None else int(value),
            "label": str(item["label"]).strip(),
        }

    def find_or_add(self, items, **defaults):
        """The things *items* name, in order and each once.

        One whose value the catalog no longer has is looked up by name,
        as a new one is, so that nothing is entered twice.
        """
        held = self.model.objects.in_bulk(
            [item["value"] for item in items if item.get("value")]
        )
        things = []
        for item in items:
            thing = held.get(item.get("value"))
            if thing is None:
                name = {self.column: item["label"]}
                extra = {k: item.get(v, "") for k, v in self.from_item.items()}
                thing = filed_under(self.model, {**defaults, **extra}, **name)
            things.append(thing)
        return things

    # Columns of a new one that its item fills, as {column: key}.
    from_item: ClassVar[dict[str, str]] = {}


class PeopleField(PickedField):
    """The people named on a record, each with their roles."""

    from_item: ClassVar[dict[str, str]] = {"name_romanized": "romanized"}

    def __init__(self, **kwargs):
        super().__init__(Author, **kwargs)

    def read(self, item):
        romanized = str(item.get("romanized") or "").strip()
        return {
            **super().read(item),
            "romanized": romanized[: self.longest_romanized],
            "roles": unique(
                str(role["value"]) for role in item.get("roles") or []
            ),
        }

    longest_romanized = Author._meta.get_field("name_romanized").max_length


def _items(things):
    column = LABEL_COLUMNS[things.model]
    return [
        {"value": thing.pk, "label": getattr(thing, column)}
        for thing in things.all()
    ]


def _posted(field):
    """The items a picker was sent with, for the page to show again."""
    try:
        return json.loads(field.value() or "[]")
    except ValueError:
        return []


class CopyForm(forms.Form):
    """What a person says of their own copy, when adding a record found
    in another catalog."""

    shelves = PickedField(Location)
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={"class": INPUT_CLASSES, "rows": 2, "dir": "auto"}
        ),
    )

    @property
    def chosen(self):
        """What the shelf picker holds, for the page to start from."""
        return {"shelves": _posted(self["shelves"])}

    def save_to(self, record):
        """Keep what the form says on *record*."""
        record.notes = self.cleaned_data["notes"]
        record.save(update_fields=["notes", "updated_at"])
        record.locations.set(
            self.fields["shelves"].find_or_add(self.cleaned_data["shelves"])
        )


class RecordForm(forms.ModelForm):
    """Form for manual entry and editing of bibliographic records.

    What the form shows when it is saved is what the record has: a
    person, publisher, subject or shelf taken off the form is taken off
    the record.
    """

    people = PeopleField()
    publishers = PickedField(Publisher)
    subjects = PickedField(Subject)
    shelves = PickedField(Location)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A year is known to the year unless the form says otherwise.
        self.fields["date_of_publication_precision"].required = False
        record = self.instance
        if record.pk:
            self.initial.setdefault("people", self._people_on(record))
            self.initial.setdefault("publishers", _items(record.publishers))
            self.initial.setdefault("subjects", _items(record.subjects))
            self.initial.setdefault("shelves", _items(record.locations))

    @staticmethod
    def _people_on(record):
        return [
            {
                "value": link.author.pk,
                "label": link.author.name,
                "romanized": link.author.name_romanized,
                "roles": [
                    {"value": role, "label": role_names([role])}
                    for role in link.roles
                ],
            }
            for link in record.contributions.select_related("author")
        ]

    @property
    def chosen(self):
        """What every picker holds, for the page to start from."""
        code = self["language"].value()
        held = {
            name: _posted(self[name])
            for name in ("people", "publishers", "subjects", "shelves")
        }
        held["language"] = (
            [{"value": code, "label": language_name(code)}]
            if (code or "").strip()
            else []
        )
        return held

    def clean_date_of_publication_precision(self):
        return (
            self.cleaned_data["date_of_publication_precision"] or Record.YEAR
        )

    def clean_language(self):
        code = self.cleaned_data["language"]
        refuse_unlisted_language(code, self.initial.get("language"))
        return code

    def clean_people(self):
        people = self.cleaned_data["people"]
        already = {}
        if self.instance.pk:
            already = dict(
                self.instance.contributions.values_list("author_id", "roles")
            )
        for person in people:
            refuse_unlisted_roles(
                person["roles"], already.get(person.get("value"), ())
            )
        return people

    def _save_m2m(self):
        super()._save_m2m()
        record, chosen = self.instance, self.cleaned_data
        people = self.fields["people"].find_or_add(chosen["people"])
        record.set_contributors(
            zip(people, (person["roles"] for person in chosen["people"]))
        )
        record.publishers.set(
            self.fields["publishers"].find_or_add(
                chosen["publishers"], place=record.place_of_publication
            )
        )
        record.subjects.set(
            self.fields["subjects"].find_or_add(
                chosen["subjects"], source="local"
            )
        )
        record.locations.set(
            self.fields["shelves"].find_or_add(chosen["shelves"])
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
        help_texts: ClassVar[dict[str, str]] = {
            "title": "As the title page gives it.",
            "title_romanized": (
                "In Latin letters, if the title is in another script: "
                "“Mishneh Torah”."
            ),
            "subtitle": "What follows the title: “A history of the Jews”.",
            "date_of_publication_precision": (
                "For a decade or a century, any year in it will do: 1957 "
                "known to the decade is the 1950s."
            ),
            "place_of_publication": (
                "The city, as the book gives it: “New York”."
            ),
        }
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
            "language": forms.HiddenInput(
                attrs={":value": "items.length ? items[0].value : ''"}
            ),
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
