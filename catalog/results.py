"""What the catalog shows for a search: the records that match, narrowed
by the reader's filters, counted by facet, sorted and paged.

A search with nothing typed matches every record, so the catalog's front
page and a search are one page with one set of filters.

Values chosen within one facet widen the set -- Hebrew or Yiddish -- and
choices in different facets narrow it -- Hebrew, from the 1950s. Each
facet is counted over the records the other facets allow, so the values
beside a chosen one keep their counts and can still be added to it.
"""

from dataclasses import dataclass, replace
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Count, F, IntegerField, Prefetch, Q
from django.db.models.expressions import ExpressionWrapper
from django.urls import reverse

from catalog import search
from catalog.language_codes import language_name
from catalog.models import (
    IN_A_DECADE,
    Author,
    Contribution,
    Location,
    Publisher,
    Record,
    Series,
    Subject,
)

PAGE_SIZE = 25

# Sort orders, by the value the page sends. Relevance needs words to
# weigh, so it is offered, and is the default, only when there are some;
# with nothing typed the newest additions come first.
SORTS = {
    "relevance": "Relevance",
    "added": "Date added, newest first",
    "year": "Year, newest first",
    "year-asc": "Year, oldest first",
}
_ORDERING = {
    "added": ("-created_at", "-pk"),
    "year": (
        F("date_of_publication").desc(nulls_last=True),
        "-created_at",
        "-pk",
    ),
    "year-asc": (
        F("date_of_publication").asc(nulls_last=True),
        "-created_at",
        "-pk",
    ),
}

# The facets, in the order the page lists them: the request parameter,
# the heading, and how many values show before "Show more".
FACETS = (
    ("language", "Language", 7),
    ("decade", "Date", 6),
    ("subject", "Subject", 5),
    ("shelf", "Shelf", 5),
)

# Filters with no column of values beside the results. The browse lists
# and the record page link to the records of one author, publisher,
# place or series, and the page that opens shows it as a filter to take
# out: the heading, and the model and field its name is in.
LINKED = (
    ("author", "Author", Author, "name"),
    ("publisher", "Publisher", Publisher, "name"),
    ("place", "Place", None, ""),
    ("series", "Series", Series, "title"),
)

# Everything a search can be narrowed by, in the order a URL carries it.
FILTERS = (
    *(key for key, _, _, _ in LINKED),
    *(key for key, _, _ in FACETS),
)

# Where the filters kept outside the record's own row are kept.
_THROUGH = {
    "author": (Contribution, "author_id"),
    "publisher": (Record.publishers.through, "publisher_id"),
    "series": (Record.series.through, "series_id"),
    "subject": (Record.subjects.through, "subject_id"),
    "shelf": (Record.locations.through, "location_id"),
}

# Marks a record's URL as opened from a list. The rest of that list's
# parameters follow it, so the record page can find the list again.
FROM_LIST = ("from", "search")

# Subjects and shelves can run to thousands; past this many, a reader
# narrows by searching instead of by scrolling a list.
MANY_VALUES_LIMIT = 30

# An archive can be traced to dozens of people and bodies. With more than
# MANY_NAMES, a line of results gives FIRST_NAMES of them and counts the
# rest, which the record's page has.
MANY_NAMES = 5
FIRST_NAMES = 3

# A record's publishers in the order it names them, as its place of
# publication does. The field names the rows that link the two, which is
# what Django calls them seen from a publisher.
PUBLISHERS_IN_ORDER = Prefetch(
    "publishers",
    queryset=Publisher.objects.order_by("Record_publishers+__pk"),
)

_PREFETCH = ("contributions__author", PUBLISHERS_IN_ORDER, "locations")


# SQLite's integers have 64 bits, and it refuses to compare one with a
# number past them. No id or decade is near this.
_LARGEST = 10**18


def _ints(values):
    """The ids and decades in *values*. Anything that cannot be one is
    passed over."""
    out = []
    for value in values:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if abs(number) < _LARGEST and number not in out:
            out.append(number)
    return tuple(out)


def _strings(values):
    out = []
    for value in values:
        value = value.strip()
        if value and value not in out:
            out.append(value)
    return tuple(out)


@dataclass(frozen=True)
class Selection:
    """What the reader asked for: the words, the filters, the order, the
    page, and the record shown in the preview."""

    path: str = "/"
    query: str = ""
    author: tuple = ()
    publisher: tuple = ()
    place: tuple = ()
    series: tuple = ()
    language: tuple = ()
    decade: tuple = ()
    subject: tuple = ()
    shelf: tuple = ()
    sort: str = "added"
    page: str = "1"
    selected: str = ""

    @classmethod
    def from_request(cls, request):
        data = request.GET
        query = data.get("q", "").strip()
        sort = data.get("sort", "")
        if sort not in SORTS or (sort == "relevance" and not query):
            sort = "relevance" if query else "added"
        return cls(
            path=request.path,
            query=query,
            author=_ints(data.getlist("author")),
            publisher=_ints(data.getlist("publisher")),
            place=_strings(data.getlist("place")),
            series=_ints(data.getlist("series")),
            language=_strings(data.getlist("language")),
            decade=_ints(data.getlist("decade")),
            subject=_ints(data.getlist("subject")),
            shelf=_ints(data.getlist("shelf")),
            sort=sort,
            page=data.get("page", "1"),
            selected=data.get("selected", "").strip(),
        )

    @property
    def default_sort(self):
        return "relevance" if self.query else "added"

    @property
    def filtered(self):
        return any(getattr(self, key) for key in FILTERS)

    def sorts(self):
        """The sort orders this search offers, as (value, label)."""
        return [
            (value, label)
            for value, label in SORTS.items()
            if value != "relevance" or self.query
        ]

    def params(self, **changes):
        """The request parameters for this selection, with *changes*.

        Defaults are left out, and any change starts again at the first
        page with no record picked, since the list it named is gone.
        """
        state = replace(self, **{"page": "1", "selected": "", **changes})
        pairs = []
        if state.query:
            pairs.append(("q", state.query))
        for key in FILTERS:
            pairs += [(key, str(value)) for value in getattr(state, key)]
        if state.sort != state.default_sort:
            pairs.append(("sort", state.sort))
        if state.page != "1":
            pairs.append(("page", state.page))
        if state.selected:
            pairs.append(("selected", state.selected))
        return pairs

    def url(self, **changes):
        pairs = self.params(**changes)
        return f"{self.path}?{urlencode(pairs)}" if pairs else self.path

    def toggle_url(self, facet, value):
        """The page with *value* added to *facet*, or taken out of it."""
        chosen = getattr(self, facet)
        if value in chosen:
            chosen = tuple(v for v in chosen if v != value)
        else:
            chosen = (*chosen, value)
        return self.url(**{facet: chosen})

    def clear_url(self):
        return self.url(**{key: () for key in FILTERS})

    def record_query(self):
        """What a record's URL carries to say which list it is from."""
        return urlencode([FROM_LIST, *self.params()])


@dataclass
class FacetValue:
    value: object
    label: str
    count: int
    selected: bool
    url: str
    share: float = 0.0


@dataclass
class Facet:
    key: str
    label: str
    shown: list
    more: list

    @property
    def more_selected(self):
        return any(value.selected for value in self.more)


def _narrow(records, selection, skip=None):
    """*records* narrowed by every filter the reader chose but *skip*."""
    for key, (through, column) in _THROUGH.items():
        chosen = getattr(selection, key)
        if chosen and key != skip:
            records = records.filter(
                pk__in=through.objects.filter(
                    **{f"{column}__in": chosen}
                ).values("record_id")
            )
    if selection.place:
        records = records.filter(place_of_publication__in=selection.place)
    if skip != "language" and selection.language:
        records = records.filter(language__in=selection.language)
    if skip != "decade" and selection.decade:
        years = Q()
        for decade in selection.decade:
            years |= Q(
                date_of_publication__gte=decade,
                date_of_publication__lte=decade + 9,
            )
        records = records.filter(IN_A_DECADE & years)
    return records


def _language_counts(records):
    """(code, count) for *records*, the most common first. Some records
    have blanks where the code goes, which name no language."""
    rows = (
        records.values("language")
        .annotate(n=Count("pk"))
        .order_by("-n", "language")
    )
    return [
        (row["language"], row["n"]) for row in rows if row["language"].strip()
    ]


def decade_counts(records):
    """(decade, count) for *records*, newest decade first. A decade is
    its first year, so a record from 950 is in decade 950, which sorts
    as a number. A record whose year is known only to the century is
    in none."""
    decade = ExpressionWrapper(
        F("date_of_publication") / 10 * 10, output_field=IntegerField()
    )
    rows = (
        records.filter(IN_A_DECADE)
        .annotate(decade=decade)
        .values("decade")
        .annotate(n=Count("pk"))
        .order_by("-decade")
    )
    return [(row["decade"], row["n"]) for row in rows]


def _related_counts(records, through, key, chosen):
    """Counts of the records under each subject or shelf, largest first,
    with any chosen one that falls outside the largest included."""
    rows = (
        through.objects.filter(record__in=records)
        .values(key)
        .annotate(n=Count("record_id"))
        .order_by("-n", key)
    )
    counts = [(row[key], row["n"]) for row in rows[:MANY_VALUES_LIMIT]]
    listed = {value for value, _ in counts}
    missing = [value for value in chosen if value not in listed]
    if missing:
        found = {
            row[key]: row["n"]
            for row in rows.filter(**{f"{key}__in": missing})
        }
        counts += [(value, found.get(value, 0)) for value in missing]
    return counts


def _facets(base, selection):
    facets = []
    for key, label, shown in FACETS:
        records = _narrow(base, selection, skip=key)
        chosen = getattr(selection, key)
        if key == "language":
            counts = _language_counts(records)
            labels = {code: language_name(code) for code, _ in counts}
            labels.update({code: language_name(code) for code in chosen})
        elif key == "decade":
            counts = decade_counts(records)
            labels = {
                decade: f"{decade}s"
                for decade in (*[d for d, _ in counts], *chosen)
            }
        elif key == "subject":
            counts = _related_counts(
                records, Record.subjects.through, "subject_id", chosen
            )
            labels = dict(
                Subject.objects.filter(
                    pk__in=[pk for pk, _ in counts]
                ).values_list("pk", "heading")
            )
        else:
            counts = _related_counts(
                records, Record.locations.through, "location_id", chosen
            )
            labels = dict(
                Location.objects.filter(
                    pk__in=[pk for pk, _ in counts]
                ).values_list("pk", "label")
            )

        listed = {value for value, _ in counts}
        counts += [(value, 0) for value in chosen if value not in listed]
        largest = max((n for _, n in counts), default=0)
        values = [
            FacetValue(
                value=value,
                label=labels.get(value, str(value)),
                count=n,
                selected=value in chosen,
                url=selection.toggle_url(key, value),
                share=round(n / largest * 100, 1) if largest else 0.0,
            )
            for value, n in counts
        ]
        if values:
            facets.append(Facet(key, label, values[:shown], values[shown:]))
    return facets


@dataclass
class Row:
    """One record as a line of results shows it."""

    record: Record
    url: str
    preview_url: str
    byline: list
    language: str
    shelves: str

    @property
    def record_id(self):
        return self.record.record_id

    @property
    def romanized_title(self):
        romanized = self.record.title_romanized
        return romanized if romanized != self.record.title else ""


def record_url(record, selection=None):
    """The record's page, opened from the list *selection* describes."""
    url = reverse(
        "catalog:record_detail",
        kwargs={"record_id": record.record_id, "slug": record.slug or "-"},
    )
    return f"{url}?{selection.record_query()}" if selection else url


def series_url(series):
    """Where *series* opens: a set at its volumes, and a publisher's
    series at its records in the catalog."""
    if series.is_work_set:
        return reverse("browse-set", args=[series.pk])
    return Selection(path=reverse("home"), series=(series.pk,)).url()


def _row(record, selection):
    authors = [link.author.name for link in record.contributions.all()]
    if len(authors) > MANY_NAMES:
        more = len(authors) - FIRST_NAMES
        authors = [*authors[:FIRST_NAMES], f"and {more} more"]
    publishers = [publisher.name for publisher in record.publishers.all()]
    imprint = [
        part
        for part in (record.place_of_publication, ", ".join(publishers))
        if part
    ]
    byline = [
        part for part in ("; ".join(authors), " : ".join(imprint)) if part
    ]
    preview_url = reverse(
        "record_preview", kwargs={"record_id": record.record_id}
    )
    return Row(
        record=record,
        url=record_url(record, selection),
        preview_url=f"{preview_url}?{selection.record_query()}",
        byline=byline,
        language=language_name(record.language),
        shelves=", ".join(
            location.label for location in record.locations.all()
        ),
    )


@dataclass
class Results:
    selection: Selection
    page: object
    rows: list
    facets: list
    chosen: list

    @property
    def count(self):
        return self.page.paginator.count

    @property
    def previous_url(self):
        if not self.page.has_previous():
            return ""
        return self.selection.url(page=str(self.page.previous_page_number()))

    @property
    def next_url(self):
        if not self.page.has_next():
            return ""
        return self.selection.url(page=str(self.page.next_page_number()))


def _ordered_ids(filtered, selection):
    """The record ids of *filtered*, in the order the list shows them."""
    if selection.sort == "relevance":
        allowed = set(filtered.values_list("record_id", flat=True))
        return [
            record_id
            for record_id in search.ranked_record_ids(selection.query)
            if record_id in allowed
        ]
    return list(
        filtered.order_by(*_ORDERING[selection.sort]).values_list(
            "record_id", flat=True
        )
    )


def _page_rows(filtered, selection):
    if selection.sort == "relevance":
        ranked = _ordered_ids(filtered, selection)
        page = Paginator(ranked, PAGE_SIZE).get_page(selection.page)
        found = {
            record.record_id: record
            for record in Record.objects.filter(
                record_id__in=list(page.object_list)
            ).prefetch_related(*_PREFETCH)
        }
        records = [
            found[record_id]
            for record_id in page.object_list
            if record_id in found
        ]
    else:
        ordered = filtered.order_by(*_ORDERING[selection.sort])
        page = Paginator(
            ordered.prefetch_related(*_PREFETCH), PAGE_SIZE
        ).get_page(selection.page)
        records = list(page.object_list)
    return page, [_row(record, selection) for record in records]


def _matching(selection):
    """Every record the words typed match, before any filter."""
    base = Record.objects.all()
    if selection.query:
        base = search.filter_matching(base, selection.query)
    return base


def _chosen_linked(selection):
    """The chosen values that are in no facet, named, to take out."""
    chosen = []
    for key, heading, model, name in LINKED:
        values = getattr(selection, key)
        names = {}
        if values and model is not None:
            names = dict(
                model.objects.filter(pk__in=values).values_list("pk", name)
            )
        chosen += [
            (
                heading,
                FacetValue(
                    value=value,
                    label=names.get(value, str(value)),
                    count=0,
                    selected=True,
                    url=selection.toggle_url(key, value),
                ),
            )
            for value in values
        ]
    return chosen


def first_rows(selection, limit):
    """The first *limit* rows of *selection*, without the rest of the
    page they would be on."""
    records = _narrow(_matching(selection), selection)
    ordered = records.order_by(*_ORDERING[selection.sort])
    return [
        _row(record, selection)
        for record in ordered.prefetch_related(*_PREFETCH)[:limit]
    ]


def find(selection):
    """The results page for *selection*."""
    base = _matching(selection)
    facets = _facets(base, selection)
    page, rows = _page_rows(_narrow(base, selection), selection)
    chosen = _chosen_linked(selection) + [
        (facet.label, value)
        for facet in facets
        for value in (*facet.shown, *facet.more)
        if value.selected
    ]
    return Results(selection, page, rows, facets, chosen)


@dataclass
class Place:
    """Where a record stands in the list it was opened from.

    The position is None when the record is not in that list any more,
    as after an edit that took out the word it was found by; the way
    back to the list still stands.
    """

    query: str
    total: int
    back_url: str
    position: int | None = None
    previous_url: str = ""
    next_url: str = ""


def list_opened_from(request):
    """The list *request* says its record was opened from, or None."""
    name, value = FROM_LIST
    if request.GET.get(name) != value:
        return None
    selection = Selection.from_request(request)
    path = reverse("catalog_search" if selection.query else "home")
    return replace(selection, path=path, page="1", selected="")


def place_in_list(record, selection):
    """*record*'s place in the list *selection* describes."""
    ids = _ordered_ids(_narrow(_matching(selection), selection), selection)
    place = Place(selection.query, len(ids), selection.url())
    if record.record_id not in ids:
        return place
    index = ids.index(record.record_id)
    # Back to the page of results the record is on, at its row.
    back = selection.url(
        page=str(index // PAGE_SIZE + 1), selected=record.record_id
    )
    place.back_url = f"{back}#{record.record_id}"
    place.position = index + 1
    beside = {
        found.record_id: record_url(found, selection)
        for found in Record.objects.filter(
            record_id__in=ids[max(index - 1, 0) : index + 2]
        )
    }
    if index > 0:
        place.previous_url = beside[ids[index - 1]]
    if index + 1 < len(ids):
        place.next_url = beside[ids[index + 1]]
    return place


def previewable():
    """The records, with what the preview of one shows."""
    return Record.objects.prefetch_related(
        "contributions__author",
        "subjects",
        PUBLISHERS_IN_ORDER,
        "locations",
        "series",
    )


def preview_record(selection, rows):
    """The record the preview shows: the one picked, or the first row."""
    queryset = previewable()
    if selection.selected:
        record = queryset.filter(record_id=selection.selected).first()
        if record is not None:
            return record
    if rows:
        return queryset.get(pk=rows[0].record.pk)
    return None


def catalog_totals():
    """The counts the catalog's front page leads with."""
    return {
        "records": Record.objects.count(),
        "authors": Contribution.objects.values("author").distinct().count(),
        "languages": len(_language_counts(Record.objects.all())),
    }
