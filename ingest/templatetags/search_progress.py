"""The list of catalogs a search is asking, as it starts."""

from django import template

from ingest.progress import first_asked

register = template.Library()


@register.inclusion_tag("ingest/_search_progress.html")
def catalogs_asked(kind):
    """Each catalog a search of *kind* ("isbn" or "title") asks first,
    with no answer yet."""
    return {"lines": first_asked(kind)}
