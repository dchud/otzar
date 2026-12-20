from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from catalog import record_page, results
from catalog.models import Record, SeriesVolume
from catalog.search import remove_from_index


def record_detail(request, record_id, slug=None):
    """Display a single bibliographic record."""
    try:
        record = Record.objects.prefetch_related(
            "contributions__author",
            "subjects",
            "publishers",
            "locations",
            "series",
            "external_identifiers",
            "title_page_images",
            Prefetch(
                "series_volumes",
                queryset=SeriesVolume.objects.select_related("series"),
            ),
        ).get(record_id=record_id)
    except Record.DoesNotExist:
        raise Http404("Record not found")

    if slug is None:
        return redirect(
            "catalog:record_detail",
            record_id=record.record_id,
            slug=record.slug or "-",
        )

    opened_from = results.list_opened_from(request)
    sets = record_page.sets(record)
    context = {
        "record": record,
        "place": (
            results.place_in_list(record, opened_from) if opened_from else None
        ),
        "list_query": opened_from.record_query() if opened_from else "",
        "search_query": opened_from.query if opened_from else "",
        "people": record_page.people(record),
        "description": record_page.description(record, sets),
        "sets": sets,
        "long_summary": record_page.is_long(record.summary),
        "long_notes": record_page.is_long(record.catalog_notes),
        "identifiers": record_page.identifiers(record),
        "same_people": record_page.same_people(record),
        "same_subjects": record_page.same_subjects(record),
        "marc_fields": record_page.marc_fields(record),
    }
    return render(request, "catalog/record_detail.html", context)


@staff_member_required
def delete_record(request, record_id):
    """Delete a record (staff only, POST required)."""
    record = get_object_or_404(Record, record_id=record_id)
    if request.method == "POST":
        remove_from_index(record_id)
        record.delete()
        return redirect("home")
    return redirect(
        "catalog:record_detail", record_id=record_id, slug=record.slug
    )
