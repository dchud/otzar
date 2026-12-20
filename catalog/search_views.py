from django.shortcuts import get_object_or_404, render

from catalog import results
from catalog.models import Record


def catalog_search(request):
    """The catalog: every record, or those a search matches, in the
    frame of filters, results and preview.

    With nothing typed the page is the catalog's front page, newest
    additions first, under the collection's totals and its browse lists.
    """
    selection = results.Selection.from_request(request)
    found = results.find(selection)
    context = {
        "selection": selection,
        "results": found,
        "preview": results.preview_record(selection, found.rows),
        "list_query": selection.record_query(),
        "search_query": selection.query,
    }
    if not selection.query:
        context["totals"] = results.catalog_totals()
        context["browse_lists"] = results.browse_lists()
    return render(request, "catalog/search.html", context)


def record_preview(request, record_id):
    """One record as the preview pane beside the results shows it."""
    record = get_object_or_404(
        Record.objects.prefetch_related(
            "contributions__author",
            "subjects",
            "publishers",
            "locations",
            "series",
        ),
        record_id=record_id,
    )
    opened_from = results.list_opened_from(request)
    context = {
        "preview": record,
        "list_query": opened_from.record_query() if opened_from else "",
    }
    return render(request, "catalog/_record_preview.html", context)
