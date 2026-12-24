"""Tag support for the ingest mode bar.

The bar (``_ingest_nav.html``) reads its current route from the
resolver rather than from view context, so no view needs to know it
exists. The pending count follows the same rule: a tag the bar calls
itself, rather than a key every view that includes the bar would have
to remember to pass in.
"""

from django import template

from ingest.models import ScanResult

register = template.Library()


@register.simple_tag
def pending_scan_count():
    """How many scans wait in the review queue, as the page is drawn.

    The badges it fills are kept in step after that by the count every
    htmx answer carries; see ``ingest.middleware``.
    """
    return ScanResult.queue_count()
