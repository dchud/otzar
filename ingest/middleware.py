"""The queue's count, sent with every htmx answer."""

from ingest.models import ScanResult

QUEUE_COUNT_HEADER = "X-Queue-Count"


class QueueCountMiddleware:
    """Send the review queue's count with every htmx answer.

    The Queue badges are counted when a page is drawn, but scans join
    and leave the queue while it stays open: one sent from a phone, a
    title page read, a scan added or discarded on another screen. The
    lists on the ingest screens ask the server every few seconds, and
    every answer to a signed-in cataloger carries the count in this
    header. ``static/js/queue-count.js`` sets each badge from it, so
    the badges keep up without asking for anything themselves.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.headers.get("HX-Request") and (
            request.user.is_authenticated
        ):
            response[QUEUE_COUNT_HEADER] = str(ScanResult.queue_count())
        return response
