from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from catalog import record_page, results
from catalog.models import Record
from catalog.search import ensure_fts_table, remove_from_index
from otzar.staff import staff_session_required


def record_detail(request, record_id, slug=None):
    """Display a single bibliographic record."""
    try:
        record = Record.objects.prefetch_related(
            "contributions__author",
            "subjects",
            results.PUBLISHERS_IN_ORDER,
            "locations",
            "series",
            "external_identifiers",
            "title_page_images",
            "series_volumes",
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
        "marc_records": record_page.marc_records(record),
    }
    return render(request, "catalog/record_detail.html", context)


@staff_session_required
@require_POST
def delete_record(request, record_id):
    """Delete a record and its entry in the search index, or neither.

    The index is made first where it has not been, as it is before any
    other change to it.
    """
    record = get_object_or_404(Record, record_id=record_id)
    with transaction.atomic():
        ensure_fts_table()
        record.delete()
        remove_from_index(record_id)
    return redirect("home")
