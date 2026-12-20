"""The records a scan found in other catalogs, and what is already here.

A candidate is the dict ``sources.marc.parse_record`` makes of a
catalog's record. It stays on its ``ScanResult``; a page names one by its
key.
"""

import hashlib
import json
from collections import defaultdict

from catalog.isbn import both_forms
from catalog.models import ExternalIdentifier
from sources.marc import stored_control_field

# The catalogs whose own number for a record is kept with it. LC's is
# the LCCN, which every candidate carries in a field of its own.
CONTROL_NUMBER_TYPES = {"NLI": "NLI", "DNB": "DNB"}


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


def control_number(candidate):
    """The type and value of the number its own catalog files this
    record under, or None."""
    kind = CONTROL_NUMBER_TYPES.get(candidate.get("source_catalog"))
    number = stored_control_field(candidate.get("source_marc"), "001")
    if not kind or not number or not number.strip():
        return None
    return kind, number.strip()


def isbns(candidate):
    """Every ISBN on *candidate*. One record can stand for a whole set
    and carry one for each volume."""
    entries = candidate.get("isbns")
    if entries is None:
        entries = [{"value": candidate.get("isbn")}]
    values = ((entry.get("value") or "").strip() for entry in entries)
    return [value for value in values if value]


def _numbers(candidate):
    """The numbers that name this edition, as ``(type, value)``."""
    numbers = {
        ("ISBN", form)
        for value in isbns(candidate)
        for form in both_forms(value)
    }
    for kind, key in (("LCCN", "lccn"), ("OCLC", "oclc")):
        value = (candidate.get(key) or "").strip()
        if value:
            numbers.add((kind, value))
    own = control_number(candidate)
    if own:
        numbers.add(own)
    return numbers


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


def for_display(candidates, matches=None):
    """What the pages show for each of *candidates*: the candidate, its
    key, and the records already here under one of its numbers.

    *matches*, when given, runs parallel to *candidates* and carries
    each one's :class:`sources.score.Match`.
    """
    candidates = candidates or []
    numbers = [_numbers(candidate) for candidate in candidates]
    here = _records_by_number(set().union(*numbers))
    items = []
    for candidate, its_numbers in zip(candidates, numbers):
        held = {
            record.pk: record
            for number in its_numbers
            for record in here.get(number, ())
        }
        items.append(
            {
                "data": candidate,
                "key": candidate_key(candidate),
                "held": [held[pk] for pk in sorted(held)],
            }
        )
    for item, match in zip(items, matches or ()):
        item["match"] = match
    return items


def held_under_isbn(isbn):
    """The records already here with *isbn*, in either length."""
    numbers = {("ISBN", form) for form in both_forms(isbn)}
    held = {
        record.pk: record
        for records in _records_by_number(numbers).values()
        for record in records
    }
    return [held[pk] for pk in sorted(held)]
