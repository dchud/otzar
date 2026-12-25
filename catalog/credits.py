"""Which catalog a record's details came from.

A record is one catalog's, and other catalogs' records for the same book
can have filled what that one left out (see ``ingest.filling``). Each of
those is kept as an ``OtherSource``, with the values it gave. A record
credits a catalog with a detail for as long as something it gave is on
the record as it was given, so that whatever a person has since written
is theirs, whichever way they changed it.
"""

import unicodedata

from django.utils.text import get_text_list

from sources.catalogs import OWN_NUMBERS, named

# The details a catalog can be credited with, by the name each has in a
# sentence, in the order a sentence lists them.
DETAILS = {
    "volume": "volume",
    "title_romanized": "romanized title",
    "responsibility": "statement of responsibility",
    "people": "people",
    "names": "romanized names",
    "edition": "edition",
    "place": "place",
    "publisher": "publisher",
    "year": "year",
    "extent": "page count",
    "series": "series",
    "language": "language",
    "summary": "summary",
    "notes": "notes",
    "subjects": "subjects",
    "LCC": "call number",
    "DDC": "Dewey number",
    "ISBN": "ISBN",
    "LCCN": "LCCN",
    "OCLC": "OCLC number",
    **{code: f"{c.short} number" for code, c in OWN_NUMBERS.items()},
}

# The ones that are numbers, which go by their identifier type.
NUMBERS = ("LCC", "DDC", "ISBN", "LCCN", "OCLC", *OWN_NUMBERS)


def number_name(kind, count, beside=False):
    """What to call *count* numbers of one kind. *beside* is for when the
    record has others of it: "another ISBN", "more ISBNs"."""
    name = DETAILS[kind] + ("s" if count > 1 else "")
    if not beside:
        return name
    return f"{'more' if count > 1 else 'another'} {name}"


# How to read each detail off a record, as a list of values.
_VALUES = {
    "volume": lambda r: [f"{r.volume_part_number} : {r.volume_part_title}"],
    "title_romanized": lambda r: [r.title_romanized],
    "responsibility": lambda r: [r.statement_of_responsibility],
    "people": lambda r: [c.author.name for c in r.contributions.all()],
    "names": lambda r: [
        c.author.name_romanized for c in r.contributions.all()
    ],
    "edition": lambda r: [r.edition],
    "place": lambda r: [r.place_of_publication],
    "publisher": lambda r: [p.name for p in r.publishers.all()],
    "year": lambda r: [f"{r.date_of_publication_display} : {r.year_display}"],
    "extent": lambda r: [r.physical_description],
    "series": lambda r: [series.title for series in r.series.all()],
    "language": lambda r: [r.language],
    "summary": lambda r: [r.summary],
    "notes": lambda r: [r.catalog_notes],
    "subjects": lambda r: [s.heading for s in r.subjects.all()],
}


def values(record, key):
    """What *record* has for the detail *key*, as a list."""
    if key in NUMBERS:
        return [
            identifier.value
            for identifier in record.external_identifiers.all()
            if identifier.identifier_type == key
        ]
    return _VALUES[key](record)


def given(record, details=(), names=(), numbers=()):
    """What to keep of the values a source gave *record*, by detail.

    *details* are the ones that are all its own, and are read off the
    record. *names* are the romanized names and *numbers* the pairs of
    type and value that it added beside others.
    """
    gave = {key: values(record, key) for key in details}
    if names:
        gave["names"] = [unicodedata.normalize("NFC", name) for name in names]
    for kind, value in numbers:
        gave.setdefault(kind, []).append(value)
    return gave


def credited(record, gave):
    """The names of the details in *gave* that are still on *record*."""
    names = []
    for key, name in DETAILS.items():
        if key not in gave:
            continue
        now = values(record, key)
        still = [value for value in gave[key] if value in now]
        if not still:
            continue
        if key in NUMBERS:
            name = number_name(key, len(still), len(now) > len(still))
        names.append(name)
    return names


def line(record):
    """The catalogs *record* came from and what each is credited with,
    to follow "Record from": "the National Library of Israel; subjects
    and LCCN from the Library of Congress", or "Open Library"."""
    parts = [named(record.source_catalog)]
    for other in record.other_sources.all():
        what = get_text_list(credited(record, other.gave), "and")
        if not what:
            continue
        whose = (
            "another of its records"
            if other.catalog == record.source_catalog
            else named(other.catalog)
        )
        parts.append(f"{what} from {whose}")
    return "; ".join(filter(None, parts))
