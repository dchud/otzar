import re
from collections import defaultdict

from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.shortcuts import render

from catalog.models import Author, Location, Publisher, Record, Series, Subject
from catalog.results import decade_counts
from catalog.utils import strip_marc_punctuation

ITEMS_PER_PAGE = 25

HEBREW_RE = re.compile(r"[\u0590-\u05FF]")


def _paginate(request, queryset, per_page=ITEMS_PER_PAGE):
    paginator = Paginator(queryset, per_page)
    page_number = request.GET.get("page")
    return paginator.get_page(page_number)


def browse_index(request):
    return render(request, "catalog/browse/index.html")


def author_browse(request):
    authors = (
        Author.objects.annotate(record_count=Count("records"))
        .filter(record_count__gt=0)
        .order_by("name")
    )
    page_obj = _paginate(request, authors)
    return render(
        request, "catalog/browse/authors.html", {"page_obj": page_obj}
    )


def title_browse(request):
    """List records by title, Hebrew-script titles first, then Latin."""
    hebrew_records = (
        Record.objects.filter(title__regex=r"[\u0590-\u05FF]")
        .order_by("title")
        .values_list("pk", flat=True)
    )
    latin_records = (
        Record.objects.exclude(title__regex=r"[\u0590-\u05FF]")
        .order_by("title")
        .values_list("pk", flat=True)
    )
    # Combine the two ordered querysets by pk ordering
    ordered_pks = list(hebrew_records) + list(latin_records)

    # Use a single queryset preserving the ordering
    if ordered_pks:
        from django.db.models import Case, Value, When

        ordering = Case(
            *[When(pk=pk, then=Value(i)) for i, pk in enumerate(ordered_pks)]
        )
        records = Record.objects.filter(pk__in=ordered_pks).order_by(ordering)
    else:
        records = Record.objects.none()

    page_obj = _paginate(request, records)
    return render(
        request, "catalog/browse/titles.html", {"page_obj": page_obj}
    )


def subject_browse(request):
    subjects = (
        Subject.objects.annotate(record_count=Count("records"))
        .filter(record_count__gt=0)
        .order_by("heading")
    )
    page_obj = _paginate(request, subjects)
    return render(
        request, "catalog/browse/subjects.html", {"page_obj": page_obj}
    )


def publisher_browse(request):
    publishers = (
        Publisher.objects.annotate(record_count=Count("records"))
        .filter(record_count__gt=0)
        .order_by("name")
    )
    page_obj = _paginate(request, publishers)
    return render(
        request, "catalog/browse/publishers.html", {"page_obj": page_obj}
    )


def date_browse(request):
    """The decades records were published in, oldest first, with counts.

    Each links to the catalog filtered to that decade. The decades are
    the ones search's Date filter offers, so the two never disagree.
    """
    decades = list(reversed(decade_counts(Record.objects.all())))
    page_obj = _paginate(request, decades)
    return render(request, "catalog/browse/dates.html", {"page_obj": page_obj})


def location_browse(request):
    locations = (
        Location.objects.annotate(record_count=Count("records"))
        .filter(record_count__gt=0)
        .order_by("label")
    )
    page_obj = _paginate(request, locations)
    return render(
        request, "catalog/browse/locations.html", {"page_obj": page_obj}
    )


def author_detail(request, pk, slug=None):
    author = Author.objects.get(pk=pk)
    records = Record.objects.filter(authors=author).order_by("-created_at")
    page_obj = _paginate(request, records)
    return render(
        request,
        "catalog/browse/author_detail.html",
        {"author": author, "page_obj": page_obj},
    )


def subject_detail(request, pk, slug=None):
    subject = Subject.objects.get(pk=pk)
    records = Record.objects.filter(subjects=subject).order_by("-created_at")
    page_obj = _paginate(request, records)
    return render(
        request,
        "catalog/browse/subject_detail.html",
        {"subject": subject, "page_obj": page_obj},
    )


def series_browse(request):
    """List series, with the counts each kind can honestly report.

    A work-set reports how many volumes it holds and how many are
    missing, counting the volumes held whose number is not known. A
    publisher's series reports how many records carry it and
    nothing else: it has no extent, so it can have no gaps.
    """
    series_qs = Series.objects.annotate(
        record_count=Count("records", distinct=True),
        volume_count=Count("volumes", distinct=True),
        held_count=Count(
            "volumes", filter=Q(volumes__held=True), distinct=True
        ),
        gap_count=Count(
            "volumes", filter=Q(volumes__held=False), distinct=True
        ),
        unnumbered_count=F("record_count")
        - Count("volumes__record", distinct=True),
    ).order_by("title")
    page_obj = _paginate(request, series_qs)
    return render(
        request, "catalog/browse/series.html", {"page_obj": page_obj}
    )


def place_browse(request):
    """Group records by normalized place of publication, showing counts."""
    raw_places = Record.objects.exclude(place_of_publication="").values_list(
        "place_of_publication", flat=True
    )

    place_counts: dict[str, int] = defaultdict(int)
    for raw in raw_places:
        normalized = strip_marc_punctuation(raw)
        if normalized:
            place_counts[normalized] += 1

    places = sorted(place_counts.items(), key=lambda x: x[0])
    page_obj = _paginate(request, places)
    return render(
        request, "catalog/browse/places.html", {"page_obj": page_obj}
    )


def place_detail(request, place_name):
    """Show records published in a given place.

    Matches records whose place_of_publication normalizes to *place_name*
    after stripping MARC punctuation.
    """
    # Find all records, filter in Python for normalized matching
    candidates = Record.objects.exclude(place_of_publication="").order_by(
        "title"
    )
    matching_pks = [
        r.pk
        for r in candidates.only("pk", "place_of_publication")
        if strip_marc_punctuation(r.place_of_publication) == place_name
    ]
    records = Record.objects.filter(pk__in=matching_pks).order_by("title")
    page_obj = _paginate(request, records)
    return render(
        request,
        "catalog/browse/place_detail.html",
        {"place_name": place_name, "page_obj": page_obj},
    )
