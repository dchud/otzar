"""Pings to a dead-man's-switch service such as healthchecks.io.

A scheduled command requests its check's URL after a good run, and the
URL with ``/fail`` appended, carrying the errors, after a bad one. The
service alerts when the success ping is late, which covers a scheduler
that stopped running the command as well as a failed run.
"""

import httpx

TIMEOUT_SECONDS = 10


def ping(url, errors):
    """Report one run to the check at *url*: a success when *errors*
    is empty, a failure carrying them otherwise.

    Raises ``httpx.HTTPError`` when the request fails or the service
    rejects it. A mistyped check URL answers 404; that ping was not
    counted, so it is a failure like an unreachable host.
    """
    if errors:
        response = httpx.post(
            url.rstrip("/") + "/fail",
            content="\n".join(errors).encode(),
            timeout=TIMEOUT_SECONDS,
        )
    else:
        response = httpx.get(url, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
