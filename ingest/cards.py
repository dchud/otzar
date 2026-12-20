"""The records a search found, each set out as a catalog card.

A card reads as the page of the record it would become: the same values,
in the same order, from the same code (``ingest.candidates.as_record``
and ``catalog.record_page``). It adds what a person choosing between
several needs to know: which catalog it is from, whether the book is
already here, what it does not give, and the facts on which it and the
others for the same book disagree.
"""

from dataclasses import dataclass, field

from django.utils.text import get_text_list

from catalog import record_page
from catalog.isbn import both_forms
from catalog.utils import strip_marc_punctuation
from ingest import comparison
from ingest.candidates import (
    already_here,
    as_record,
    candidate_key,
    identifiers,
    isbn_entries,
)
from sources.score import AGREED, DISAGREED, PARTIAL


def words(items):
    """ "year, edition and size"."""
    return get_text_list(list(items), "and")


@dataclass(frozen=True)
class Piece:
    """Part of a statement: a value, marked when the other cards for the
    book disagree on it, or the punctuation between two values."""

    text: str
    differs: bool = False
    punctuation: bool = False


@dataclass(frozen=True)
class CardNumber:
    """A number on a card. *more* counts the others of its kind."""

    label: str
    value: str
    more: int = 0


@dataclass
class Card:
    """One candidate, as a page shows it."""

    candidate: dict
    held: list = field(default_factory=list)
    match: object = None
    # The other candidates that may be the same book, and the facts on
    # which any of them all disagree.
    beside: list = field(default_factory=list)
    differs: list = field(default_factory=list)
    # The ISBN that was looked up, which is the one to show.
    isbn: str = ""

    def __post_init__(self):
        self.key = candidate_key(self.candidate)
        self.record = as_record(self.candidate)
        self.people = record_page.by_role(
            (person, person["roles"])
            for person in self.candidate.get("authors") or []
        )
        self.subjects = self.candidate.get("subjects") or []

    @property
    def source(self):
        return self.record.get_source_catalog_display()

    @property
    def printed(self):
        """The publication statement as printed, where the catalog gives
        one apart from the place, publisher and date."""
        return self.record.publication_statement

    @property
    def _imprint(self):
        imprint = record_page.imprint_of(
            self.record,
            [
                (publisher["name"], publisher["place"])
                for publisher in self.candidate.get("publishers") or []
            ],
        )
        marked = {comparison.YEAR, comparison.PUBLISHER} & set(self.differs)
        if imprint.repeats(self.printed) and not marked:
            return []
        pieces = []

        def add(text, separator, fact=""):
            if pieces:
                pieces.append(Piece(separator, punctuation=True))
            pieces.append(Piece(text, differs=fact in self.differs))

        if imprint.place:
            add(imprint.place, "")
        for publisher in imprint.publishers:
            add(publisher, " : ", comparison.PUBLISHER)
        if imprint.date:
            add(imprint.date, ", ", comparison.YEAR)
        if imprint.year:
            add(f"[{imprint.year}]", " ", comparison.YEAR)
        return pieces

    @property
    def _extents(self):
        how_much = {comparison.PAGES, comparison.VOLUMES} & set(self.differs)
        for number, line in enumerate(
            record_page.statements(self.record.physical_description)
        ):
            extent, size = comparison.extent_and_size(line)
            pieces = [Piece(extent, differs=bool(how_much) and number == 0)]
            if size:
                pieces += [
                    Piece(" ; ", punctuation=True),
                    Piece(size, differs=comparison.SIZE in self.differs),
                ]
            yield pieces

    @property
    def _series(self):
        title = strip_marc_punctuation(self.candidate.get("series_title"))
        if not title:
            return []
        volume = strip_marc_punctuation(self.candidate.get("series_volume"))
        pieces = [Piece("(", punctuation=True), Piece(title)]
        if volume:
            pieces += [Piece(" ; ", punctuation=True), Piece(volume)]
        return [*pieces, Piece(")", punctuation=True)]

    @property
    def statements(self):
        """The card's paragraph, in ISBD order: edition, imprint, extent,
        series and language, each a list of pieces."""
        edition = comparison.EDITION in self.differs
        language = record_page.language_note(self.record.language)
        found = [
            *(
                [Piece(line, differs=edition)]
                for line in record_page.statements(self.record.edition)
            ),
            self._imprint,
            *self._extents,
            self._series,
            [Piece(language)] if language else [],
        ]
        return [pieces for pieces in found if pieces]

    @property
    def volume_differs(self):
        return comparison.VOLUME in self.differs

    def _isbn(self):
        entries = isbn_entries(self.candidate)
        if not entries:
            return None
        looked_up = set(both_forms(self.isbn))
        value, note = next(
            (
                entry
                for entry in entries
                if looked_up & set(both_forms(entry[0]))
            ),
            entries[0],
        )
        note = note.strip("() ")
        # One number is often given in both lengths.
        books = {min(both_forms(v), default=v) for v, _ in entries}
        return CardNumber(
            "ISBN", f"{value} ({note})" if note else value, len(books) - 1
        )

    @property
    def numbers(self):
        """The numbers a person can check against the book."""
        by_kind = dict(identifiers(self.candidate))
        for kind, label in record_page.IDENTIFIERS:
            if kind == "ISBN":
                if number := self._isbn():
                    yield number
            elif kind in by_kind and kind not in ("NLI", "DNB"):
                yield CardNumber(label, by_kind[kind])

    @property
    def missing(self):
        """What the record does not give: "subjects and LCCN"."""
        return words(
            name
            for name, has, expected in DETAILS
            if not has(self.candidate)
            and (expected or any(has(other) for other in self.beside))
        )

    @property
    def more(self):
        """What the rest of the record is called, under the card."""
        has_notes = self.record.summary or self.record.catalog_notes
        return "Notes and MARC" if has_notes else "MARC"

    @property
    def marc_fields(self):
        return record_page.marc_fields(self.record.source_marc)

    @property
    def agreement(self):
        """How the record compares with what was read off the title page:
        "title and author agree; date differs"."""
        by_verdict = {AGREED: [], PARTIAL: [], DISAGREED: []}
        for verdict in self.match.verdicts if self.match else ():
            by_verdict[verdict.verdict].append(verdict.field)

        def say(fields, one, many):
            return (
                [f"{words(fields)} {one if len(fields) == 1 else many}"]
                if fields
                else []
            )

        return "; ".join(
            [
                *say(by_verdict[AGREED], "agrees", "agree"),
                *say(by_verdict[PARTIAL], "agrees in part", "agree in part"),
                *say(by_verdict[DISAGREED], "differs", "differ"),
            ]
        )


def _has(key):
    return lambda candidate: bool(candidate.get(key))


# What a record can give, whether a candidate does, and whether to say so
# when it does not even if no other record for the book does either.
DETAILS = (
    ("romanized title", _has("title_romanized"), False),
    ("people", _has("authors"), True),
    ("edition", _has("edition"), False),
    ("publisher", _has("publishers"), True),
    ("year", _has("date"), True),
    ("pages", _has("physical_description"), True),
    ("series", _has("series_title"), False),
    ("subjects", _has("subjects"), True),
    ("call number", _has("lc_classification"), False),
    ("Dewey number", _has("dewey_classification"), False),
    ("ISBN", lambda candidate: bool(isbn_entries(candidate)), False),
    ("LCCN", _has("lccn"), False),
    ("OCLC number", _has("oclc"), False),
)


@dataclass
class Group:
    """The cards that may be for one book."""

    cards: list

    @property
    def differs(self):
        return words(self.cards[0].differs)


@dataclass
class Found:
    """Everything a search found, for a page to show."""

    groups: list

    def __iter__(self):
        return iter(self.groups)

    @property
    def cards(self):
        return [card for group in self.groups for card in group.cards]

    @property
    def sources(self):
        """The catalogs the records are from: "the National Library of
        Israel and the Library of Congress"."""
        sources = dict.fromkeys(card.source for card in self.cards)
        return words(f"the {source}" for source in sources if source)


def lay_out(candidates, matches=None, isbn=""):
    """*candidates* as cards, those that may be one book together.

    *matches*, when given, runs parallel to *candidates* and carries
    each one's :class:`sources.score.Match`. *isbn* is the number that
    was looked up.
    """
    candidates = candidates or []
    matches = matches or [None] * len(candidates)
    held = already_here(candidates)
    groups = []
    for positions in comparison.same_book(candidates):
        members = [candidates[position] for position in positions]
        differs = comparison.differences(members)
        groups.append(
            Group(
                [
                    Card(
                        candidate=candidates[position],
                        held=held[position],
                        match=matches[position],
                        beside=[
                            candidates[other]
                            for other in positions
                            if other != position
                        ],
                        differs=differs,
                        isbn=isbn,
                    )
                    for position in positions
                ]
            )
        )
    return Found(groups)
