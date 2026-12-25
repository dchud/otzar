"""The records a scan found in other catalogs: what each would be in this
one, and what is already here.

A candidate is the dict ``sources.marc.parse_record`` makes of a
catalog's record, or ``sources.openlibrary.read_edition`` of an Open
Library edition, which has no MARC. It stays on its ``ScanResult``; a
page names one by its key.
"""

import hashlib
import json
from collections import defaultdict

from catalog.isbn import both_forms
from catalog.models import ExternalIdentifier, Record
from catalog.utils import description_text, strip_marc_punctuation
from sources.catalogs import OWN_NUMBERS
from sources.marc import YEAR, coded_year, stored_control_field


def candidate_key(candidate):
    """A short name for *candidate*, made from everything in it.

    A scan can be searched again, from another tab or another device,
    while a page still shows what it found the first time. A position in
    the list would then name a different book; this names the same one
    or nothing.
    """
    text = json.dumps(candidate, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def find_candidate(scan, key):
    """The candidate *key* names on *scan*, with its position there, or
    ``(None, None)`` when the scan no longer holds it."""
    for index, candidate in enumerate(scan.candidate_records or []):
        if candidate_key(candidate) == key:
            return index, candidate
    return None, None


def candidate_year(candidate):
    """The year a candidate's record files by, and how much of it is
    known, from 008 Date 1 in its MARC. A record with no MARC carries
    the two as ``year`` and ``year_precision``."""
    marc = candidate.get("source_marc")
    if marc is None:
        return candidate.get("year"), candidate.get("year_precision") or YEAR
    return coded_year(stored_control_field(marc, "008"))


def as_record(candidate):
    """The Record that adding *candidate* makes, not saved: its own
    columns, without the people, headings and numbers that go with it.

    The year comes from 008 Date 1 in the candidate's MARC, with how
    much of it is known; the date as printed (260/264 $c) is kept as the
    displayed date. Reading a year out of $c is never safe: it carries
    Hebrew-calendar years, brackets, ranges and corrections. An Open
    Library edition, which has no MARC, carries the year read from its
    date: see ``candidate_year``.
    """
    year, precision = candidate_year(candidate)

    def without_punctuation(name):
        return strip_marc_punctuation(candidate.get(name))

    return Record(
        title=without_punctuation("title"),
        title_romanized=without_punctuation("title_romanized"),
        volume_part_number=without_punctuation("volume_part_number"),
        volume_part_title=without_punctuation("volume_part_title"),
        statement_of_responsibility=without_punctuation(
            "statement_of_responsibility"
        ),
        date_of_publication=year,
        date_of_publication_precision=precision,
        date_of_publication_display=without_punctuation("date"),
        place_of_publication=without_punctuation("place"),
        language=candidate.get("language") or "",
        source_marc=candidate.get("source_marc"),
        source_catalog=candidate.get("source_catalog") or "",
        **description_text(candidate),
    )


def control_number(candidate):
    """The type and value of the number its own catalog files this
    record under, or None: 001 in its MARC, or for a record with no
    MARC, its ``control_number``."""
    code = candidate.get("source_catalog")
    number = candidate.get("control_number") or stored_control_field(
        candidate.get("source_marc"), "001"
    )
    if code not in OWN_NUMBERS or not number or not number.strip():
        return None
    return code, number.strip()


def isbn_entries(candidate):
    """Every ISBN on *candidate*, each with the note the catalog gave of
    what it is for, if any. One record can stand for a whole set and
    carry one for each volume."""
    entries = candidate.get("isbns")
    if entries is None:
        entries = [{"value": candidate.get("isbn")}]
    values = [
        ((entry.get("value") or "").strip(), entry.get("qualifier") or "")
        for entry in entries
    ]
    return [(value, note) for value, note in values if value]


def isbns(candidate):
    """Every ISBN on *candidate*."""
    return [value for value, _ in isbn_entries(candidate)]


# The numbers a candidate has one of, by the key each is under.
_SINGLE_NUMBERS = (
    ("LCCN", "lccn"),
    ("OCLC", "oclc"),
    ("LCC", "lc_classification"),
    ("DDC", "dewey_classification"),
)
# Numbers that say what a book is about, and not which book it is.
CLASSIFICATION = {"LCC", "DDC"}


def identifiers(candidate):
    """The numbers the record keeps, as ``(type, value)``."""
    numbers = [("ISBN", value) for value in isbns(candidate)]
    own = control_number(candidate)
    if own:
        numbers.append(own)
    for kind, key in _SINGLE_NUMBERS:
        value = (candidate.get(key) or "").strip()
        if value:
            numbers.append((kind, value))
    return numbers


def _numbers(candidate):
    """The numbers that name this edition, an ISBN in both lengths."""
    return {
        (kind, form)
        for kind, value in identifiers(candidate)
        if kind not in CLASSIFICATION
        for form in (both_forms(value) if kind == "ISBN" else [value])
    }


# SQLite limits how many values one query can carry.
_VALUES_PER_QUERY = 500


def _records_by_number(numbers):
    """The catalog's records under each of *numbers*."""
    values = sorted({value for _, value in numbers})
    found = defaultdict(list)
    for start in range(0, len(values), _VALUES_PER_QUERY):
        for identifier in (
            ExternalIdentifier.objects.filter(
                value__in=values[start : start + _VALUES_PER_QUERY]
            )
            .select_related("record")
            .prefetch_related("record__locations")
        ):
            number = identifier.identifier_type, identifier.value
            found[number].append(identifier.record)
    return found


def already_here(candidates):
    """For each of *candidates*, the records already here under one of
    its numbers."""
    numbers = [_numbers(candidate) for candidate in candidates]
    here = _records_by_number(set().union(*numbers))
    held = []
    for its_numbers in numbers:
        records = {
            record.pk: record
            for number in its_numbers
            for record in here.get(number, ())
        }
        held.append([records[pk] for pk in sorted(records)])
    return held


def held_under_isbn(isbn):
    """The records already here with *isbn*, in either length."""
    numbers = {("ISBN", form) for form in both_forms(isbn)}
    held = {
        record.pk: record
        for records in _records_by_number(numbers).values()
        for record in records
    }
    return [held[pk] for pk in sorted(held)]
