from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from catalog import browse, results, sets
from catalog.models import Series


def _list_or_404(key):
    try:
        return browse.LISTS[key]
    except KeyError:
        raise Http404("No such list") from None


def browse_index(request):
    """Browsing starts at the authors, with the other lists beside them."""
    return redirect("browse-list", "authors")


def browse_list(request, key):
    """One list, in the frame: the lists, the entries, and the records
    under the entry picked."""
    shown = _list_or_404(key)
    page = browse.Page(shown, browse.Choice.from_request(request, shown))
    picked = page.picked()
    context = {
        "browse_lists": browse.links(current=key),
        "list": shown,
        "found": page,
        "picked": picked,
    }
    if picked is not None:
        context.update(browse.preview(shown, picked))
    return render(request, "catalog/browse/list.html", context)


def browse_preview(request, key):
    """One entry as the preview pane beside its list shows it."""
    shown = _list_or_404(key)
    entry = shown.find(request.GET.get("value", ""))
    if entry is None:
        raise Http404("No such entry")
    return render(
        request, "catalog/browse/_preview.html", browse.preview(shown, entry)
    )


def browse_set(request, series_id):
    """A work issued in parts, with its volumes laid out. A publisher's
    series has none, and its records open in the catalog."""
    series = get_object_or_404(Series, pk=series_id)
    if not series.is_work_set:
        return redirect(results.series_url(series))
    return render(
        request,
        "catalog/set.html",
        {"series": series, "volumes": sets.volumes(series)},
    )
