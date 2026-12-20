"""Filling what a record leaves out from other catalogs' records for the
same book.

The record a person picks describes the book. The others give only the
details it does not have, so nothing it says is replaced or mixed with
what another catalog says. Nothing here decides that two records are for
the same edition: a person does, by choosing which to include.

A number that names the book, such as an ISBN, is a detail of its own,
and is missing unless the picked record has that very one. That is how
the book is known again whichever catalog finds it next.
"""

from dataclasses import dataclass, field

from django.utils.text import get_text_list

from catalog.credits import DETAILS, NUMBERS, number_name
from catalog.isbn import both_forms
from catalog.relators import role_names
from catalog.utils import strip_marc_punctuation
from ingest.authority import normalize_for_comparison
from ingest.candidates import (
    CLASSIFICATION,
    as_record,
    candidate_key,
    identifiers,
)
from sources.catalogs import OWN_NUMBERS
from sources.marc import non_latin_letters

# The details that are columns of the record, by the columns each takes.
COLUMNS = {
    "volume": ("volume_part_number", "volume_part_title"),
    "title_romanized": ("title_romanized",),
    "responsibility": ("statement_of_responsibility",),
    "edition": ("edition",),
    "place": ("place_of_publication",),
    "year": (
        "date_of_publication",
        "date_of_publication_precision",
        "date_of_publication_display",
    ),
    "extent": ("physical_description",),
    "language": ("language",),
    "summary": ("summary",),
    "notes": ("catalog_notes",),
}


def _person(person):
    roles = role_names(person["roles"])
    return f"{person['name']} ({roles})" if roles else person["name"]


def details(candidate):
    """What *candidate* gives besides numbers, by detail, each as a line
    of text."""
    record = as_record(candidate)
    found = {
        key: " : ".join(filter(None, (getattr(record, c) for c in columns)))
        for key, columns in COLUMNS.items()
        if key != "year"
    }
    found["year"] = record.get_date_display()
    found["people"] = "; ".join(map(_person, candidate.get("authors") or []))
    found["publisher"] = "; ".join(
        publisher["name"] for publisher in candidate.get("publishers") or []
    )
    found["series"] = " ; ".join(
        value
        for key in ("series_title", "series_volume")
        if (value := strip_marc_punctuation(candidate.get(key)))
    )
    found["subjects"] = "; ".join(candidate.get("subjects") or [])
    return {key: " ".join(text.split()) for key, text in found.items() if text}


def _lacking(candidate):
    """The details *candidate* leaves out. A title in Latin letters has
    no romanized form to leave out."""
    given = details(candidate)
    if not non_latin_letters(candidate.get("title")):
        given["title_romanized"] = ""
    return [
        key
        for key in DETAILS
        if key not in NUMBERS and key != "names" and key not in given
    ]


def _romanized_names(candidate):
    """The romanized names *candidate* gives, by the same names in their
    own script."""
    return {
        normalize_for_comparison(person["name"]): person["name_romanized"]
        for person in candidate.get("authors") or []
        if person["name_romanized"] and non_latin_letters(person["name"])
    }


def _forms(number):
    """The ways one number is written: an ISBN has two lengths."""
    kind, value = number
    forms = both_forms(value) if kind == "ISBN" else ()
    return {(kind, form) for form in (value, *forms)}


def _new_numbers(had, offered):
    """Those of *offered* to add to the numbers *had*. A call number or a
    Dewey number says what a book is about, and one is enough."""
    kinds = {kind for kind, _ in had}
    forms = set().union(*map(_forms, had))
    return [
        number
        for number in offered
        if (
            number[0] not in kinds
            if number[0] in CLASSIFICATION
            else not _forms(number) & forms
        )
    ]


@dataclass
class Addition:
    """What one other record adds."""

    candidate: dict
    # By key, each as a line of text.
    details: dict = field(default_factory=dict)
    # The romanized names, by the name each is for.
    names: dict = field(default_factory=dict)
    # Pairs of type and value.
    numbers: list = field(default_factory=list)
    # The kinds of number there were without it.
    kinds_before: set = field(default_factory=set)

    def _matters(self, kind):
        """Whether numbers of this kind are a reason to include the
        record. Its catalog's own number for it is not, nor is another
        library's number for a book that has one. A further ISBN is what
        the next barcode may say."""
        if kind in OWN_NUMBERS:
            return False
        return kind == "ISBN" or kind not in self.kinds_before

    @property
    def main_numbers(self):
        return [
            (kind, value)
            for kind, value in self.numbers
            if self._matters(kind)
        ]

    def described(self, numbers):
        """Its details and *numbers*, as pairs of a name and a line of
        text, in the order a sentence lists them."""
        texts = dict(self.details)
        if self.names:
            texts["names"] = "; ".join(self.names.values())
        values = {}
        for kind, value in numbers:
            values.setdefault(kind, []).append(value)
        for key, name in DETAILS.items():
            if key in values:
                count = len(values[key])
                beside = key in self.kinds_before
                yield number_name(key, count, beside), ", ".join(values[key])
            elif key in texts:
                yield name, texts[key]


class Filled:
    """A picked candidate, and what each of *others* adds to it. Where
    two could give one detail, the first does."""

    def __init__(self, picked, others=()):
        self.picked = picked
        self.additions = []
        lacking = _lacking(picked)
        unromanized = {
            normalize_for_comparison(person["name"])
            for person in picked.get("authors") or []
            if not person["name_romanized"]
        }
        numbers = identifiers(picked)
        for other in others:
            given = details(other)
            adds = Addition(
                other,
                details={key: given[key] for key in lacking if key in given},
                names={
                    name: romanized
                    for name, romanized in _romanized_names(other).items()
                    if name in unromanized
                },
                numbers=_new_numbers(numbers, identifiers(other)),
                kinds_before={kind for kind, _ in numbers},
            )
            lacking = [key for key in lacking if key not in adds.details]
            unromanized -= adds.names.keys()
            numbers = [*numbers, *adds.numbers]
            self.additions.append(adds)
        self.numbers = numbers

    def giver(self, key):
        """The candidate to read the detail *key* from."""
        for adds in self.additions:
            if key in adds.details:
                return adds.candidate
        return self.picked

    def record(self):
        """The Record this makes, not saved, as `as_record` makes one of
        a candidate alone."""
        record = as_record(self.picked)
        for adds in self.additions:
            given = as_record(adds.candidate)
            for key in adds.details:
                for column in COLUMNS.get(key, ()):
                    setattr(record, column, getattr(given, column))
        return record

    def people(self):
        """The people, with the romanized names the others add."""
        romanized = {}
        for adds in self.additions:
            romanized.update(adds.names)
        return [
            {
                **person,
                "name_romanized": person["name_romanized"]
                or romanized.get(normalize_for_comparison(person["name"]), ""),
            }
            for person in self.giver("people").get("authors") or []
        ]


# What a record is expected to have, and is said not to when it does not.
_EXPECTED = ("people", "publisher", "year", "extent", "subjects")


def missing(candidate, others):
    """The names of what *candidate* leaves out, of the details any
    record should have and those that one of *others* gives."""
    filled = Filled(candidate, others)
    absent = {key for key in _lacking(candidate) if key in _EXPECTED}
    for adds in filled.additions:
        absent.update(adds.details, ["names"] if adds.names else ())
        absent.update(kind for kind, _ in adds.main_numbers)
    had = {kind for kind, _ in identifiers(candidate)}
    return [name for key, name in DETAILS.items() if key in absent - had]


# More of a summary or a note than this does not help anybody decide
# whether to take it.
_SHOWN = 160


def _shortened(text):
    return (
        text if len(text) <= _SHOWN else text[:_SHOWN].rsplit(" ", 1)[0] + " …"
    )


class Offer:
    """Another record for the book, as the page for one record offers to
    include it: *card* is that record's, marked where the two differ."""

    def __init__(self, picked, card):
        (adds,) = Filled(picked, [card.candidate]).additions
        self.card = card
        self.candidate = card.candidate
        self.key = candidate_key(card.candidate)
        # What it is included for: "the Dewey number and LCCN", or ""
        # when it has nothing to add.
        names = [name for name, _ in adds.described(adds.main_numbers)]
        self.what = get_text_list(names, "and")
        if names and not names[0].startswith(("another", "more")):
            self.what = f"the {self.what}"
        self.values = [
            (name, _shortened(text))
            for name, text in adds.described(adds.numbers)
        ]
