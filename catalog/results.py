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
from django.db.models import Count, F, IntegerField, Q
from django.db.models.expressions import ExpressionWrapper
from django.urls import reverse

from catalog import search
from catalog.language_codes import language_name
from catalog.models import (
    IN_A_DECADE,
    Author,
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

# Subjects and shelves can run to thousands; past this many, a reader
# narrows by searching instead of by scrolling a list.
MANY_VALUES_LIMIT = 30

_PREFETCH = ("authors", "publishers", "locations")


def _ints(values):
    out = []
    for value in values:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number not in out:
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
    language: tuple = ()
    decade: tuple = ()
    subject: tuple = ()
    shelf: tuple = ()
    sort: str = "added"
    full: bool = False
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
            language=_strings(data.getlist("language")),
            decade=_ints(data.getlist("decade")),
            subject=_ints(data.getlist("subject")),
            shelf=_ints(data.getlist("shelf")),
            sort=sort,
            full=data.get("rows") == "full",
            page=data.get("page", "1"),
            selected=data.get("selected", "").strip(),
        )

    @property
    def default_sort(self):
        return "relevance" if self.query else "added"

    @property
    def filtered(self):
        return any(getattr(self, key) for key, _, _ in FACETS)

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
        for key, _, _ in FACETS:
            pairs += [(key, str(value)) for value in getattr(state, key)]
        if state.sort != state.default_sort:
            pairs.append(("sort", state.sort))
        if state.full:
            pairs.append(("rows", "full"))
        if state.page != "1":
            pairs.append(("page", state.page))
        if state.selected:
            pairs.append(("selected", state.selected))
        return pairs

    def url(self, **changes):
        pairs = self.params(**changes)
        return f"{self.path}?{urlencode(pairs)}" if pairs else self.path

    @property
    def two_lines_url(self):
        return self.url(full=False)

    @property
    def full_url(self):
        return self.url(full=True)

    def toggle_url(self, facet, value):
        """The page with *value* added to *facet*, or taken out of it."""
        chosen = getattr(self, facet)
        if value in chosen:
            chosen = tuple(v for v in chosen if v != value)
        else:
            chosen = (*chosen, value)
        return self.url(**{facet: chosen})

    def clear_url(self):
        return self.url(**{key: () for key, _, _ in FACETS})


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
    """*records* narrowed by every facet the reader chose but *skip*."""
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
    if skip != "subject" and selection.subject:
        records = records.filter(
            pk__in=Record.subjects.through.objects.filter(
                subject_id__in=selection.subject
            ).values("record_id")
        )
    if skip != "shelf" and selection.shelf:
        records = records.filter(
            pk__in=Record.locations.through.objects.filter(
                location_id__in=selection.shelf
            ).values("record_id")
        )
    return records


def _language_counts(records):
    rows = (
        records.exclude(language="")
        .values("language")
        .annotate(n=Count("pk"))
        .order_by("-n", "language")
    )
    return [(row["language"], row["n"]) for row in rows]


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


def record_url(record):
    return reverse(
        "catalog:record_detail",
        kwargs={"record_id": record.record_id, "slug": record.slug or "-"},
    )


def _row(record):
    authors = [author.name for author in record.authors.all()]
    publishers = [publisher.name for publisher in record.publishers.all()]
    imprint = [
        part
        for part in (record.place_of_publication, ", ".join(publishers))
        if part
    ]
    byline = [
        part for part in ("; ".join(authors), " : ".join(imprint)) if part
    ]
    return Row(
        record=record,
        url=record_url(record),
        preview_url=reverse(
            "record_preview", kwargs={"record_id": record.record_id}
        ),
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


def _page_rows(filtered, selection):
    if selection.sort == "relevance":
        allowed = set(filtered.values_list("record_id", flat=True))
        ranked = [
            record_id
            for record_id in search.ranked_record_ids(selection.query)
            if record_id in allowed
        ]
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
    return page, [_row(record) for record in records]


def find(selection):
    """The results page for *selection*."""
    base = Record.objects.all()
    if selection.query:
        base = search.filter_matching(base, selection.query)
    facets = _facets(base, selection)
    page, rows = _page_rows(_narrow(base, selection), selection)
    chosen = [
        (facet.label, value)
        for facet in facets
        for value in (*facet.shown, *facet.more)
        if value.selected
    ]
    return Results(selection, page, rows, facets, chosen)


def preview_record(selection, rows):
    """The record the preview shows: the one picked, or the first row."""
    queryset = Record.objects.prefetch_related(
        "authors", "subjects", "publishers", "locations", "series"
    )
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
        "authors": Author.objects.count(),
        "languages": Record.objects.exclude(language="")
        .values("language")
        .distinct()
        .count(),
    }


def browse_lists():
    """Each browse list, with how many entries it holds."""
    return [
        ("Authors", reverse("browse-authors"), Author.objects.count()),
        ("Titles", reverse("browse-titles"), Record.objects.count()),
        ("Subjects", reverse("browse-subjects"), Subject.objects.count()),
        ("Series", reverse("browse-series"), Series.objects.count()),
        (
            "Publishers",
            reverse("browse-publishers"),
            Publisher.objects.count(),
        ),
        ("Locations", reverse("browse-locations"), Location.objects.count()),
        ("Dates", reverse("browse-dates"), None),
    ]
