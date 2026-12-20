"""What a record's page shows, set out the way a catalog card is.

A card labels little. Place, publisher, date, extent and series run on
in one paragraph, in the order and with the punctuation ISBD gives
them, and a reader knows each by its place and its form. The same holds
for numbered subjects. What cannot be told from its form, such as which
number is the LCCN, keeps a label beside it.
"""

import re
from dataclasses import dataclass
from itertools import groupby

from django.db.models import Count
from django.urls import reverse

from catalog.language_codes import language_name
from catalog.models import Record, Series
from catalog.relators import role_names
from catalog.results import Selection, series_url
from sources.catalogs import OWN_NUMBERS

# A summary or a set of notes longer than this, in characters, opens
# folded, so that a long list of contents does not push the subjects and
# the numbers off the screen.
LONG_TEXT = 700

# How many related records the page lists before it links to the rest.
SAME_PEOPLE_SHOWN = 3
SAME_SUBJECTS_SHOWN = 4

# A record for a whole set can carry an ISBN for every volume and
# binding. With more than MANY_VALUES of one kind, the page shows
# FIRST_VALUES of them and folds the rest.
MANY_VALUES = 5
FIRST_VALUES = 3

# The identifiers, in the order the page gives them, with their labels.
IDENTIFIERS = (
    ("LCC", "Call number"),
    ("DDC", "Dewey"),
    ("ISBN", "ISBN"),
    ("LCCN", "LCCN"),
    ("OCLC", "OCLC"),
    *((code, catalog.short) for code, catalog in OWN_NUMBERS.items()),
    ("VIAF", "VIAF"),
)

# A role named by one word that takes a plain s: editor, translator,
# artist. Anything else ("author of introduction") stays as it is.
_ONE_WORD_ROLE = re.compile(r"[a-z]+[rt]")


@dataclass
class People:
    """The people who did the same thing for a book, and what it was."""

    authors: list
    role: str


def people(record):
    """The record's people, by what they did for it."""
    return by_role((c.author, c.roles) for c in record.contributions.all())


def by_role(contributions):
    """The people in *contributions*, pairs of a person and their roles,
    those beside each other with the same roles taken together: "Heil,
    Johannes; Lieb, Ludger (editors)".

    A name under a title is taken for the author's, so the role is left
    out when that is what everyone on the record is.
    """
    groups = []
    for roles, pairs in groupby(contributions, key=lambda pair: pair[1]):
        authors = [author for author, _ in pairs]
        role = role_names(roles)
        if len(authors) > 1 and _ONE_WORD_ROLE.fullmatch(role):
            role += "s"
        groups.append(People(authors, role))
    if all(group.role in ("author", "authors") for group in groups):
        for group in groups:
            group.role = ""
    return groups


def is_long(text):
    return len(text) > LONG_TEXT or text.count("\n") > 10


def statements(text):
    """The lines of *text*, without the period the page puts back."""
    lines = (line.strip().removesuffix(".") for line in text.splitlines())
    return [line for line in lines if line]


# Around what a cataloger supplied: one pair can enclose a whole
# statement, where each value taken from it has a pair of its own.
_BRACKETS = re.compile(r"[\[\]]")


@dataclass
class Imprint:
    """Place, publisher and date: "Boston : Beacon Press, 1994"."""

    place: str
    publishers: list
    date: str
    year: str

    def __bool__(self):
        return bool(self.place or self.publishers or self.date)

    def repeats(self, statement):
        """Whether *statement*, the place, publisher and date as
        printed, says everything this does."""
        printed = _BRACKETS.sub("", statement)
        return all(
            _BRACKETS.sub("", value) in printed
            for value in (self.place, *self.publishers, self.date, self.year)
        )


def imprint(record):
    return imprint_of(
        record, [(p.name, p.place) for p in record.publishers.all()]
    )


def imprint_of(record, publishers):
    """The imprint of *record*, whose publishers are *publishers*, pairs
    of a name and a place."""
    places = dict.fromkeys(place for _, place in publishers if place)
    date = record.get_date_display().removesuffix(".")
    year = record.year_display
    return Imprint(
        place=record.place_of_publication or " ; ".join(places),
        publishers=[name for name, _ in publishers],
        date=date,
        # The year it files under, where the date as printed leaves it
        # out: a Hebrew year alone, or 195-? for the 1950s.
        year="" if year in date else year,
    )


# Codes that name no language a reader could be told the book is in.
_NO_LANGUAGE = {"und", "zxx"}


def language_note(code):
    """The language as a note says it: "In Hebrew"."""
    if code in _NO_LANGUAGE:
        return ""
    if code == "mul":
        return "In several languages"
    name = language_name(code)
    return f"In {name}" if name else ""


@dataclass
class SeriesStatement:
    series: Series
    volume: str = ""

    @property
    def url(self):
        return series_url(self.series)


def description(record, sets):
    """The card's paragraph as (kind, value) parts, in ISBD order:
    edition, imprint, extent, series, and the language as a note.

    The imprint is left out when the statement as printed, which the
    page gives above it, already says all of it."""
    series = {
        entry.series: SeriesStatement(entry.series, entry.volume)
        for entry in sets
    }
    for other in record.series.all():
        series.setdefault(other, SeriesStatement(other))
    published = imprint(record)
    if published.repeats(record.publication_statement):
        published = None
    parts = [
        *(("text", line) for line in statements(record.edition)),
        ("imprint", published),
        *(("text", line) for line in statements(record.physical_description)),
        *(("series", statement) for statement in series.values()),
        ("text", language_note(record.language)),
    ]
    return [(kind, value) for kind, value in parts if value]


@dataclass
class SetPosition:
    """The record's place in a work issued in parts, and the others.

    The place is "" for a volume whose number is not known. How many of
    those the set has is all that can be set out of them, since nothing
    says which comes first.
    """

    series: Series
    volume: str
    volumes: list
    unnumbered: int

    @property
    def url(self):
        return series_url(self.series)

    @property
    def has_others(self):
        return bool(self.volumes) or self.unnumbered > 1

    @property
    def has_gaps(self):
        return any(not volume.held for volume in self.volumes)


def sets(record):
    """The multi-volume works this record is part of.

    A position under a series since refiled as a publisher's line is
    skipped: the row survives so that the correction can be undone, but
    nobody completes such a line, so it has no volumes to set out.
    """
    places = {
        place.series_id: place.volume_number
        for place in record.series_volumes.all()
    }
    return [
        SetPosition(
            series=series,
            volume=places.get(series.pk, ""),
            volumes=list(series.volumes.select_related("record")),
            unnumbered=series.unnumbered().count(),
        )
        for series in record.series.all()
        if series.is_work_set
    ]


@dataclass
class Numbers:
    """A record's numbers of one kind: the first few, and the rest when
    there are too many to set out."""

    label: str
    shown: list
    folded: list


# Where a number can be looked up.
_LOOKUPS = {
    "LCCN": ("https://lccn.loc.gov/{}", "at the Library of Congress"),
    "VIAF": ("https://viaf.org/viaf/{}", "at VIAF"),
}


@dataclass
class Number:
    value: str
    url: str = ""
    where: str = ""


def identifiers(record):
    """The record's numbers, each kind once, the longer ISBNs first:
    the 13-digit form is the one in the barcode."""
    by_kind = {}
    for identifier in record.external_identifiers.all():
        url, where = _LOOKUPS.get(identifier.identifier_type, ("", ""))
        by_kind.setdefault(identifier.identifier_type, []).append(
            Number(identifier.value, url.format(identifier.value), where)
        )
    if "ISBN" in by_kind:
        by_kind["ISBN"].sort(key=lambda n: (-len(n.value), n.value))
    numbers = []
    for kind, label in IDENTIFIERS:
        values = by_kind.get(kind)
        if not values:
            continue
        cut = len(values) if len(values) <= MANY_VALUES else FIRST_VALUES
        numbers.append(Numbers(label, values[:cut], values[cut:]))
    return numbers


@dataclass
class Related:
    """Some other records and what they share with this one: "by"
    somebody, "on" the same subjects. When there are more of them, the
    page links to every record that shares it, this one among them, and
    *total* counts those."""

    how: str
    what: str
    records: list
    total: int
    all_url: str

    @property
    def has_more(self):
        return self.total - 1 > len(self.records)


def same_people(record):
    """Other works by the people on this record."""
    authors = [c.author for c in record.contributions.all()]
    if not authors:
        return None
    ids = tuple(author.pk for author in authors)
    others = (
        Record.objects.filter(authors__pk__in=ids)
        .exclude(pk=record.pk)
        .distinct()
    )
    whom = authors[0].name if len(authors) == 1 else "the same people"
    return _related(
        others,
        SAME_PEOPLE_SHOWN,
        "by",
        whom,
        author=ids,
    )


def same_subjects(record):
    """Other works on this record's subjects, the most in common first."""
    ids = tuple(subject.pk for subject in record.subjects.all())
    if not ids:
        return None
    others = (
        Record.objects.filter(subjects__pk__in=ids)
        .exclude(pk=record.pk)
        .annotate(shared_subjects=Count("subjects", distinct=True))
        .order_by("-shared_subjects", "-created_at", "-pk")
    )
    what = "the same subject" + ("s" if len(ids) > 1 else "")
    return _related(
        others,
        SAME_SUBJECTS_SHOWN,
        "on",
        what,
        subject=ids,
    )


def _related(others, shown, how, what, **filters):
    records = list(others[:shown])
    if not records:
        return None
    return Related(
        how=how,
        what=what,
        records=records,
        total=others.count() + 1,
        all_url=Selection(path=reverse("home"), **filters).url(),
    )


def marc_records(record):
    """The MARC of every record this one was made from, as pairs of a
    catalog's name and the fields, the one that describes it first."""
    records = [
        (record.get_source_catalog_display(), marc_fields(record.source_marc)),
        *(
            (other.get_catalog_display(), marc_fields(other.marc))
            for other in record.other_sources.all()
        ),
    ]
    return [(catalog, fields) for catalog, fields in records if fields]


def marc_fields(source_marc):
    """A record as its catalog sent it, a field to a row."""
    fields = []
    for entry in (source_marc or {}).get("fields", []):
        if not isinstance(entry, dict):
            continue
        for tag, content in entry.items():
            if isinstance(content, dict):
                indicators = content.get("ind1", " ") + content.get(
                    "ind2", " "
                )
                subfields = [
                    {"code": code, "value": value}
                    for subfield in content.get("subfields", [])
                    if isinstance(subfield, dict)
                    for code, value in subfield.items()
                ]
            else:
                indicators = "  "
                subfields = [{"code": "", "value": str(content)}]
            fields.append(
                {
                    "tag": tag,
                    "indicators": indicators,
                    "subfields": subfields,
                }
            )
    return fields
