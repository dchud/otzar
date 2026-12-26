"""The browse lists: the authors, subjects, shelves and so on that the
catalog has records under, with how many each has.

An entry opens its records in the catalog, narrowed to it, so they come
with the filters, the orders and the preview any search has. Two kinds
of entry are pages of their own already and open that instead: a title
is one record, and a set has its volumes laid out.

A list is held whole while it is put in order and narrowed, since the
order is one the database does not know. Headings run to the thousands.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Count
from django.urls import reverse

from catalog import filing, letters, results, sets, sounds
from catalog.models import (
    Author,
    Contribution,
    Location,
    Publisher,
    Record,
    Series,
    Subject,
)

PAGE_SIZE = 50
PREVIEW_RECORDS = 5


@dataclass
class Entry:
    """One heading: what names it in a URL, how it reads, what else it
    is called, how many records are under it, the page it has of its
    own, and the language a title is in."""

    value: object
    heading: str
    count: int | None = None
    others: list = field(default_factory=list)
    subtitle: str = ""
    year: str = ""
    missing: int | None = None
    page_url: str = ""
    language: str = ""

    @cached_property
    def words(self):
        return letters.words(self.heading)

    def is_called(self, wanted, heard):
        """The name that one of the spellings *wanted* is found in, or
        else one that has words sounding like *heard*, or None."""
        names = [*filter(None, (self.heading, self.subtitle, *self.others))]
        for name in names:
            for spelling in letters.spellings(name):
                if any(each in spelling for each in wanted):
                    return name
        for name in names if heard else ():
            for reading in sounds.readings(name):
                if any(f" {each}" in f" {reading}" for each in heard):
                    return name
        return None


def _other_names(heading, romanized, variants=()):
    """The names that differ from *heading*, leaving out any with
    nothing in it to read, such as the "<>" some records have where a
    romanized title goes."""
    names = []
    for name in (romanized, *variants):
        if name not in (heading, *names) and letters.words(name):
            names.append(name)
    return names


def _authors():
    rows = (
        Author.objects.annotate(n=Count("records", distinct=True))
        .filter(n__gt=0)
        .values_list("pk", "name", "n", "name_romanized", "variant_names")
    )
    return [
        Entry(pk, name, n, _other_names(name, romanized, variants or ()))
        for pk, name, n, romanized, variants in rows
    ]


def _titles():
    records = Record.objects.only(
        "record_id",
        "slug",
        "title",
        "subtitle",
        "title_romanized",
        "language",
        "date_of_publication",
        "date_of_publication_precision",
    )
    return [
        Entry(
            record.record_id,
            record.title,
            others=_other_names(record.title, record.title_romanized),
            subtitle=record.subtitle,
            year=record.year_display,
            page_url=results.record_url(record),
            language=record.language,
        )
        for record in records
    ]


def _headings(model, name):
    """A list of *model*'s rows by the field that names each."""

    def entries():
        rows = (
            model.objects.annotate(n=Count("records"))
            .filter(n__gt=0)
            .values_list("pk", name, "n")
        )
        return [Entry(*row) for row in rows]

    return entries


def _series():
    """The series that records are under, as every list holds its
    headings. That goes for a set as well: one with no record left is
    left out, whatever volumes of it are entered."""
    rows = (
        Series.objects.annotate(n=Count("records"))
        .filter(n__gt=0)
        .prefetch_related("volumes")
    )
    return [
        Entry(
            series.pk,
            series.title,
            series.n,
            _other_names(series.title, series.title_romanized),
            missing=sets.missing(series).count if series.is_work_set else None,
            page_url=results.series_url(series) if series.is_work_set else "",
        )
        for series in rows
    ]


def _places():
    rows = (
        Record.objects.exclude(place_of_publication="")
        .values("place_of_publication")
        .annotate(n=Count("pk"))
        .values_list("place_of_publication", "n")
    )
    return [Entry(place, place, n) for place, n in rows]


def _dates():
    decades = results.decade_counts(Record.objects.all())
    return [Entry(decade, f"{decade}s", n) for decade, n in reversed(decades)]


def _distinct(through, column):
    return lambda: through.objects.values(column).distinct().count()


@dataclass(frozen=True)
class BrowseList:
    """One list: its name in a URL and on the page, what one entry and
    several are called, the catalog's filter for it, and the model an
    editor corrects its headings in."""

    key: str
    label: str
    one: str
    many: str
    filter: str
    entries: Callable
    size: Callable | None
    model: str = ""

    @property
    def is_alphabetical(self):
        return self.key != "dates"

    @property
    def is_counted(self):
        return self.key != "titles"

    @property
    def url(self):
        return reverse("browse-list", args=[self.key])

    def selection(self, entry):
        """The catalog narrowed to *entry*."""
        return results.Selection(
            path=reverse("home"), **{self.filter: (entry.value,)}
        )

    def open_url(self, entry):
        return entry.page_url or self.selection(entry).url()

    def preview_url(self, entry):
        if self.key == "titles":
            return reverse("record_preview", args=[entry.value])
        query = urlencode({"value": entry.value})
        return f"{reverse('browse-preview', args=[self.key])}?{query}"

    def edit_url(self, entry):
        """Where *entry* is corrected: in the admin, for the lists that
        have a model there. A series has a page of its own for it, which
        does not need a staff account."""
        if self.key == "series":
            return reverse("series_manage", args=[entry.value])
        if not self.model:
            return ""
        return reverse(
            f"admin:catalog_{self.model}_change", args=[entry.value]
        )

    def find(self, value):
        """The entry a URL names by *value*, or None."""
        return next(
            (
                entry
                for entry in self.entries()
                if str(entry.value) == str(value)
            ),
            None,
        )


LISTS = {
    each.key: each
    for each in (
        BrowseList(
            "authors",
            "Authors",
            "author",
            "authors",
            "author",
            _authors,
            _distinct(Contribution, "author"),
            "author",
        ),
        BrowseList(
            "titles",
            "Titles",
            "title",
            "titles",
            "",
            _titles,
            Record.objects.count,
        ),
        BrowseList(
            "subjects",
            "Subjects",
            "subject",
            "subjects",
            "subject",
            _headings(Subject, "heading"),
            _distinct(Record.subjects.through, "subject"),
            "subject",
        ),
        BrowseList(
            "series",
            "Series",
            "series",
            "series",
            "series",
            _series,
            _distinct(Record.series.through, "series"),
            "series",
        ),
        BrowseList(
            "publishers",
            "Publishers",
            "publisher",
            "publishers",
            "publisher",
            _headings(Publisher, "name"),
            _distinct(Record.publishers.through, "publisher"),
            "publisher",
        ),
        BrowseList(
            "places",
            "Places",
            "place",
            "places",
            "place",
            _places,
            lambda: (
                Record.objects.exclude(place_of_publication="")
                .values("place_of_publication")
                .distinct()
                .count()
            ),
        ),
        BrowseList(
            "dates", "Dates", "decade", "decades", "decade", _dates, None
        ),
        BrowseList(
            "shelves",
            "Shelves",
            "shelf",
            "shelves",
            "shelf",
            _headings(Location, "label"),
            _distinct(Record.locations.through, "location"),
            "location",
        ),
    )
}


def links(current=""):
    """Every list as (label, URL, size, whether it is the one shown). The
    decades have no size worth giving: it says nothing of the catalog."""
    return [
        (each.label, each.url, each.size and each.size(), each.key == current)
        for each in LISTS.values()
    ]


@dataclass
class Row:
    entry: Entry
    url: str
    preview_url: str
    also: str


@dataclass
class Letter:
    label: str
    url: str
    chosen: bool


@dataclass(frozen=True)
class Choice:
    """What the reader asked of a list."""

    find: str = ""
    letter: str = ""
    order: str = ""
    page: str = "1"
    selected: str = ""

    @classmethod
    def from_request(cls, request, shown):
        data = request.GET
        by_count = shown.is_counted and data.get("order") == "records"
        return cls(
            find=data.get("find", "").strip(),
            letter=data.get("letter", ""),
            order="records" if by_count else "",
            page=data.get("page", "1"),
            selected=data.get("selected", ""),
        )


class Page:
    """One page of a list, in order and narrowed as the reader chose."""

    def __init__(self, shown, choice):
        self.list = shown
        self.choice = choice
        entries = shown.entries()
        self.total = len(entries)
        if shown.is_alphabetical:
            entries.sort(
                key=lambda each: (filing.sort_key(each.words), each.heading)
            )
        self._matched = {}
        if choice.find:
            wanted = letters.spellings(choice.find)
            heard = sounds.readings(choice.find)
            for entry in entries:
                name = entry.is_called(wanted, heard)
                if name is not None:
                    self._matched[entry.value] = name
            entries = [each for each in entries if each.value in self._matched]
        self.letters = self._letters(entries)
        if choice.letter:
            entries = [
                each
                for each in entries
                if filing.letter(each.words) == choice.letter
            ]
        if choice.order == "records":
            entries.sort(key=lambda each: -each.count)
        self.count = len(entries)
        self.page = Paginator(entries, PAGE_SIZE).get_page(choice.page)
        self.rows = [self._row(entry) for entry in self.page]

    def url(self, **changes):
        state = {
            "find": self.choice.find,
            "letter": self.choice.letter,
            "order": self.choice.order,
            **changes,
        }
        query = urlencode(
            {key: value for key, value in state.items() if value}
        )
        return f"{self.list.url}?{query}" if query else self.list.url

    def _row(self, entry):
        """The entry's line: with its romanized form or, when it was
        found by another of its names, with that one."""
        also = entry.others[0] if entry.others else ""
        matched = self._matched.get(entry.value)
        if matched in entry.others:
            also = matched
        return Row(
            entry,
            self.list.open_url(entry),
            self.list.preview_url(entry),
            also,
        )

    def _letters(self, entries):
        """The letters with entries under them, by script. A list that
        fits on one page needs none."""
        if not self.list.is_alphabetical or (
            len(entries) <= PAGE_SIZE and not self.choice.letter
        ):
            return []
        used = {filing.letter(each.words) for each in entries}
        other = (filing.OTHER,) if filing.OTHER in used else ()
        scripts = (
            ("Latin", "ltr", (filing.NUMBERS, *filing.LATIN, *other)),
            ("Hebrew", "rtl", tuple(filing.HEBREW)),
        )
        return [
            (name, direction, [self._letter(each, used) for each in alphabet])
            for name, direction, alphabet in scripts
            if used & set(alphabet)
        ]

    def _letter(self, label, used):
        chosen = label == self.choice.letter
        url = self.url(letter="" if chosen else label)
        return Letter(label, url if label in used or chosen else "", chosen)

    @property
    def previous_url(self):
        return self.url(page=self.page.previous_page_number())

    @property
    def next_url(self):
        return self.url(page=self.page.next_page_number())

    @property
    def everything_url(self):
        return self.url(find="", letter="")

    def picked(self):
        """The entry the preview shows: the one picked, or the first."""
        for row in self.rows:
            if str(row.entry.value) == self.choice.selected:
                return row.entry
        return self.rows[0].entry if self.rows else None


def preview(shown, entry):
    """What the preview of *entry* shows, as template context."""
    if shown.key == "titles":
        return {
            "preview": results.previewable().get(record_id=entry.value),
            "list_query": "",
        }
    selection = shown.selection(entry)
    return {
        "list": shown,
        "entry": entry,
        "records": results.first_rows(selection, PREVIEW_RECORDS),
        "records_url": selection.url(),
        "edit_url": shown.edit_url(entry),
    }
