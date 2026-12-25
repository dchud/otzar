"""SRU (Search/Retrieve via URL) client for querying library catalogs.

``client_for`` gives the client for a catalog in ``sources.catalogs``.
Uses httpx for HTTP, with polite delays between requests and structured
error handling via result dataclasses.

The delay is kept by each worker process for itself. Two processes
asking one catalog at once each keep their own requests the delay
apart, so together they can send two in that time.

Successful responses are cached; see :meth:`SRUClient.search`.
"""

import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import cache

import httpx

from sources.cache import ResponseCache, ttl_for_count
from sources.catalogs import Catalog

# One shared cache for every client instance. ResponseCache holds no
# state of its own -- it is a thin wrapper over Django's cache framework,
# and the entries are keyed on endpoint plus parameters, so two clients
# pointed at different catalogs cannot collide.
_response_cache = ResponseCache()

# --- Result types ---


@dataclass
class SRUResult:
    """Structured result from an SRU request.

    success: True if the catalog answered the query.
    data: Raw XML response text on success, empty string on failure.
    error: Error description on failure, empty string on success.
    refused: True if the catalog was reached and turned this query down,
        so that another query may still be answered.
    """

    success: bool
    data: str = ""
    error: str = ""
    refused: bool = False


# --- Reading a response ---

SRU_NS = "http://www.loc.gov/zing/srw/"
_DIAGNOSTIC_NS = "http://www.loc.gov/zing/srw/diagnostic/"
_RESPONSE = f"{{{SRU_NS}}}searchRetrieveResponse"
_RESPONSE_END = "</searchRetrieveResponse>"


def parse_response(text: str) -> ET.Element | None:
    """An SRU response as XML, or None when *text* is not one.

    A catalog that is down can answer with a web page and status 200.
    VIAF sometimes appends one to a whole response, which is cut off.
    """
    for candidate in (text, text.partition(_RESPONSE_END)[0] + _RESPONSE_END):
        try:
            root = ET.fromstring(candidate)
        except ET.ParseError:
            continue
        return root if root.tag == _RESPONSE else None
    return None


def record_count(response: ET.Element) -> int | None:
    """How many records the catalog says it has for the query."""
    count = (response.findtext(f"{{{SRU_NS}}}numberOfRecords") or "").strip()
    return int(count) if count.isdecimal() else None


def diagnostic(response: ET.Element) -> str:
    """What the catalog says went wrong with the query, or "".

    Only a diagnostic about the response as a whole counts. One can also
    stand in for a single record that could not be given.
    """
    found = response.find(
        f"{{{SRU_NS}}}diagnostics/{{{_DIAGNOSTIC_NS}}}diagnostic"
    )
    if found is None:
        return ""
    parts = (
        (found.findtext(f"{{{_DIAGNOSTIC_NS}}}{name}") or "").strip()
        for name in ("message", "details")
    )
    return ": ".join(filter(None, parts)) or "Unexplained diagnostic"


def read_answer(text: str) -> tuple[SRUResult, int | None]:
    """What a catalog said, and how long to remember it, in seconds.

    The time is None for what should not be remembered: anything that is
    not an answer, and an answer that came with a diagnostic.
    """
    response = parse_response(text)
    if response is None:
        error = "The response is not an SRU response"
        return SRUResult(success=False, error=error), None
    count, problem = record_count(response), diagnostic(response)
    if problem and not count:
        return SRUResult(success=False, error=problem, refused=True), None
    if count is None:
        error = "The response gives no count of records"
        return SRUResult(success=False, error=error), None
    ttl = None if problem else ttl_for_count(count)
    return SRUResult(success=True, data=text), ttl


# --- CQL query helpers ---

# Inside a quoted CQL string a quotation mark ends it, * and ? stand for
# any letters, ^ ties a word to the start or end, and a backslash makes
# the character after it an ordinary one.
_CQL_SPECIAL_RE = re.compile(r'["\\*?^]')


def cql_value(value: str) -> str:
    """*value* as a quoted CQL string of plain words.

    A character CQL reads as more than itself becomes a space. The
    backslash that should make it ordinary is not to be relied on: VIAF
    does not take one, and the National Library of Israel refuses a word
    that ends in an escaped quotation mark. Where both forms work they
    find the same records, since a catalog files a word with a quotation
    mark inside it as the two either side.

    >>> print(cql_value('Who is a "Jew"?'))
    "Who is a Jew"
    """
    return f'"{" ".join(_CQL_SPECIAL_RE.sub(" ", value).split())}"'


def build_sru_params(
    query: str,
    version: str = "1.1",
    max_records: int = 20,
    record_schema: str = "marcxml",
) -> dict[str, str]:
    """Build the query-string parameters for an SRU searchRetrieve request."""
    return {
        "operation": "searchRetrieve",
        "version": version,
        "query": query,
        "maximumRecords": str(max_records),
        "recordSchema": record_schema,
    }


# --- SRU client ---

# How long to wait for an answer, in seconds.
REQUEST_TIMEOUT = 30
# How long to wait to connect, in seconds: far longer than a catalog that
# is up takes. One that is down does not connect at all, and fails here
# rather than after the whole of REQUEST_TIMEOUT.
CONNECT_TIMEOUT = 5
TIMEOUT = httpx.Timeout(REQUEST_TIMEOUT, connect=CONNECT_TIMEOUT)


@dataclass
class SRUClient:
    """Configurable SRU client for a single catalog endpoint.

    Parameters
    ----------
    base_url : str
        The SRU endpoint URL.
    version : str
        SRU protocol version (default ``"1.1"``).
    record_schema : str
        The format to ask for records in (default ``"marcxml"``).
    request_delay : float | None
        Seconds from one HTTP request this client makes to the next. If
        None, reads ``SRU_REQUEST_DELAY`` from the environment (default
        1).
    """

    base_url: str
    version: str = "1.1"
    record_schema: str = "marcxml"
    request_delay: float | None = None

    def __post_init__(self):
        self._turn = threading.Lock()
        self._next_request = 0.0

    def _get_delay(self) -> float:
        if self.request_delay is not None:
            return self.request_delay
        return float(os.environ.get("SRU_REQUEST_DELAY") or "1")

    def _wait_for_a_turn(self) -> None:
        """Keep requests to this catalog the delay apart, whichever
        thread of this process makes them. The first in a while waits
        for nothing. Another process keeps its own turns."""
        delay = self._get_delay()
        with self._turn:
            now = time.monotonic()
            start = max(now, self._next_request)
            self._next_request = start + delay
        if start > now:
            time.sleep(start - now)

    def search(
        self,
        query: str,
        max_records: int = 20,
    ) -> SRUResult:
        """Execute an SRU searchRetrieve request.

        Returns an ``SRUResult`` with ``success=True`` and the raw XML in
        ``data`` on success, or ``success=False`` with a message in ``error``.

        A response already cached for this endpoint and these parameters is
        returned without contacting the server. That check comes before the
        polite delay as well as before the request: the delay exists to
        space out the load this client puts on a national library, and a
        cache hit puts none there to space out.

        Only an answer is stored. A timeout, an HTTP error, a connection
        failure, a web page in place of a response, or a diagnostic leaves
        the cache untouched, so a catalog's trouble is not remembered as
        its having nothing.
        """
        params = build_sru_params(
            query=query,
            version=self.version,
            max_records=max_records,
            record_schema=self.record_schema,
        )

        cached = _response_cache.get(self.base_url, params)
        if cached is not None:
            return SRUResult(success=True, data=cached)

        self._wait_for_a_turn()
        try:
            response = httpx.get(self.base_url, params=params, timeout=TIMEOUT)
            response.raise_for_status()
        except httpx.ConnectTimeout:
            return SRUResult(
                success=False,
                error=f"No connection within {CONNECT_TIMEOUT}s",
            )
        except httpx.TimeoutException:
            return SRUResult(
                success=False,
                error=f"Request timed out after {REQUEST_TIMEOUT}s",
            )
        except httpx.HTTPStatusError as exc:
            return SRUResult(
                success=False,
                error=f"HTTP {exc.response.status_code}: {exc.response.reason_phrase}",
            )
        except httpx.HTTPError as exc:
            return SRUResult(
                success=False,
                error=f"HTTP error: {exc}",
            )

        result, ttl = read_answer(response.text)
        if ttl:
            _response_cache.set(self.base_url, params, result.data, ttl=ttl)
        return result


# --- The client for a catalog ---


@cache
def client_for(catalog: Catalog) -> SRUClient:
    """The one client in this process that asks *catalog*, so that every
    request to it from here waits for its turn."""
    address = os.environ.get(f"SRU_{catalog.code}_URL")
    return SRUClient(
        base_url=address or catalog.url,
        version=catalog.version,
        record_schema=catalog.schema,
    )
