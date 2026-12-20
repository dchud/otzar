"""Which of a search's candidates look like one book, and what they
disagree on.

Catalogs punctuate, abbreviate and romanize the same fact differently,
and one often gives more of it than another. So two values disagree only
when each says something the other does not. A fact that one candidate
gives and another leaves out, or that they give in different scripts, is
no disagreement: nothing can be told from it.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from catalog.isbn import both_forms
from ingest.candidates import isbns
from ingest.series_workflow import normalize_volume_number
from sources.normalize import (
    PUBLISHER_NOISE,
    extract_years,
    normalize_publisher,
)
from sources.score import AGREED_AT, agreement

# --- Reading a fact. Each gives None when the candidate does not have it
# or gives it in a form that cannot be compared. ---


def _years(candidate):
    """The years in the date. A Hebrew year runs over two others, so one
    given by itself stands for both."""
    date = candidate.get("date") or ""
    years = extract_years(date)
    if years and not re.search(r"\d", date):
        years |= {year - 1 for year in years}
    return years or None


_ORDINALS = {
    word: number
    for number, words in enumerate(
        (
            ("first", "ראשונה"),
            ("second", "שניה", "שנייה"),
            ("third", "שלישית"),
            ("fourth", "רביעית"),
            ("fifth", "חמישית"),
            ("sixth", "ששית", "שישית"),
            ("seventh", "שביעית"),
            ("eighth", "שמינית"),
            ("ninth", "תשיעית"),
            ("tenth", "עשירית"),
        ),
        1,
    )
    for word in words
}
_NUMBERED = re.compile(r"(\d{1,3})(?:st|nd|rd|th)?")
_LETTERED = re.compile(r"מהד(?:ורה|['׳])\s+([א-י])(?!\w)")


def _edition(candidate):
    """Which edition, by number: 2 for "2nd ed." and "Second edition"."""
    for line in candidate.get("edition") or []:
        for word in re.findall(r"\w+", line.lower()):
            if word in _ORDINALS:
                return _ORDINALS[word]
            if numbered := _NUMBERED.fullmatch(word):
                return int(numbered[1])
        if lettered := _LETTERED.search(line):
            return "אבגדהוזחטי".index(lettered[1]) + 1
    return None


def _publishers(candidate):
    return [
        normalize_publisher(publisher["name"])
        for publisher in candidate.get("publishers") or []
    ] or None


_VOLUMES = re.compile(
    r"(\d+)\s*(?:v\b|vols?\b|volumes?\b|bde?\b|bände?\b|כרכים|כרך|כר['׳])",
    re.IGNORECASE,
)
_CENTIMETRES = re.compile(
    r"(\d+)(?:\s*[x×]\s*\d+)?\s*(?:cm|ס[\"״]מ)", re.IGNORECASE
)
_ROMAN = re.compile(r"(?<!\w)[ivxlc]+(?!\w)", re.IGNORECASE)
# Abbreviations made of the same letters: volume, leaves, circa.
_NOT_ROMAN = {"v", "l", "c", "ill"}


def extent_and_size(line):
    """The two halves of a physical description: "xvii, 910 p. : ill."
    and "23 cm"."""
    extent, semicolon, size = line.rpartition(" ; ")
    return (extent, size) if semicolon else (line, "")


def _first_extent(candidate):
    """How much there is of the book. Nothing for a set still coming
    out, whose count in angle brackets is not the whole of it."""
    for line in candidate.get("physical_description") or []:
        extent = extent_and_size(line)[0].split(" : ")[0]
        return "" if "<" in extent else extent
    return ""


def _volumes(candidate):
    found = _VOLUMES.search(_first_extent(candidate))
    return int(found[1]) if found else None


def _pages(candidate):
    extent = _first_extent(candidate)
    if _VOLUMES.search(extent):
        return None
    roman = {number.lower() for number in _ROMAN.findall(extent)}
    counts = {*re.findall(r"\d+", extent), *(roman - _NOT_ROMAN)}
    return frozenset(counts) or None


def _size(candidate):
    for line in candidate.get("physical_description") or []:
        if found := _CENTIMETRES.search(line):
            return int(found[1])
    return None


def _volume(candidate):
    return normalize_volume_number(candidate.get("volume_part_number")) or None


# --- Comparing one ---


def _one_holds_the_other(a, b):
    return a <= b or b <= a


def _same_publisher(a, b):
    alike = agreement(a, b, PUBLISHER_NOISE)
    return alike is None or alike >= AGREED_AT


def _same_size(a, b):
    """Two people measuring one book can be a centimetre apart."""
    return abs(a - b) <= 1


def _equal(a, b):
    return a == b


@dataclass(frozen=True)
class Fact:
    """Something that tells one edition of a book from another."""

    name: str
    read: Callable[[dict], Any]
    agree: Callable[[Any, Any], bool] = _equal


YEAR = "year"
EDITION = "edition"
PUBLISHER = "publisher"
VOLUMES = "number of volumes"
PAGES = "pages"
SIZE = "size"
VOLUME = "volume"

# In the order a sentence lists them.
FACTS = (
    Fact(YEAR, _years, _one_holds_the_other),
    Fact(EDITION, _edition),
    Fact(PUBLISHER, _publishers, _same_publisher),
    Fact(VOLUMES, _volumes),
    Fact(PAGES, _pages, _one_holds_the_other),
    Fact(SIZE, _size, _same_size),
    Fact(VOLUME, _volume),
)


def differences(candidates):
    """The names of the facts on which any two of *candidates*
    disagree."""
    found = []
    for fact in FACTS:
        values = [fact.read(candidate) for candidate in candidates]
        given = [value for value in values if value is not None]
        if any(not fact.agree(a, b) for a, b in combinations(given, 2)):
            found.append(fact.name)
    return found


# --- Finding the ones to compare ---


@dataclass
class _Book:
    """What says that two candidates may be for one book."""

    isbns: set
    titles: list
    years: frozenset
    volume: str | None

    def may_be(self, other):
        if self.isbns & other.isbns:
            return True
        if not self.years & other.years:
            return False
        if None not in (self.volume, other.volume) and (
            self.volume != other.volume
        ):
            return False
        alike = agreement(self.titles, other.titles)
        return alike is not None and alike >= AGREED_AT


def _book(candidate):
    return _Book(
        isbns={
            form for value in isbns(candidate) for form in both_forms(value)
        },
        titles=[candidate.get("title"), candidate.get("title_romanized")],
        years=extract_years(candidate.get("date")),
        volume=_volume(candidate),
    )


def same_book(candidates):
    """The positions of *candidates*, those that may be one book
    together: they share an ISBN, or a title and a year.

    Each group stands where the first of it does, and keeps its order.
    """
    books = [_book(candidate) for candidate in candidates]
    left = list(range(len(books)))
    groups = []
    while left:
        group = [left.pop(0)]
        for position in group:
            near = [n for n in left if books[position].may_be(books[n])]
            group += near
            left = [n for n in left if n not in near]
        groups.append(sorted(group))
    return groups
