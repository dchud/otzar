"""Open Library, asked for the edition with an ISBN that no catalog has.

Open Library is not a library's catalog. Its editions are JSON of its
own, made from libraries' MARC records or from booksellers' data, and
``read_edition`` turns one into the dict ``sources.marc.parse_record``
makes of a catalog's record, so that it is offered and added like one.

An ISBN it has takes two requests. The books API gives the edition with
its authors' names, where the edition's own record names each author by
a key, to be asked for one at a time. The edition's own record gives the
languages and the series, which the books API leaves out, and is read
for everything else as well.

Requests name the application in their User-Agent, with the contact in
``settings.OPEN_LIBRARY_CONTACT`` where there is one, and are kept
``REQUEST_DELAY`` seconds apart, as Open Library asks. Its answers are
cached as the catalogs' are.
"""

import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field

import httpx
from django.conf import settings

from catalog.isbn import compact
from catalog.relators import unique
from sources.cache import ResponseCache, ttl_for_count
from sources.marc import CENTURY, DECADE, YEAR, oclc_number
from sources.sru import CONNECT_TIMEOUT, REQUEST_TIMEOUT, TIMEOUT

logger = logging.getLogger(__name__)

BASE_URL = "https://openlibrary.org"
BOOKS_API = f"{BASE_URL}/api/books"

# Seconds from one request to Open Library to the next, within a worker
# process.
REQUEST_DELAY = 1

# What the application calls itself in a User-Agent.
APPLICATION = "otzar"

_response_cache = ResponseCache()

# An edition's key, which is its number at Open Library: OL22378020M.
_EDITION_KEY_RE = re.compile(r"/books/(OL\d+M)")

# A code in MARC's list of languages, which ends an Open Library
# language's key: "/languages/eng".
_LANGUAGE_CODE_RE = re.compile(r"[a-z]{3}")

# The ISBD mark an extent can end in, before the details that follow it
# in MARC: "x, 1012 p. :".
_TRAILING_MARK_RE = re.compile(r"\s*[:;,/+=]\s*$")

# The full stop that ends an edition statement in ISBD, after a bracket:
# "[2003 ed.].". One after an abbreviation, "2nd ed.", is part of it.
_EDITION_STOP_RE = re.compile(r"(?<=\])\.$")

# A year in a date as Open Library gives it, which is free text:
# "1999", "December 1, 1990". Not part of a longer number, nor a decade
# such as "1990s".
_YEAR_RE = re.compile(r"(?<!\d)\d{4}(?![\ds])")
# A decade or a century that is not known to the year, as a catalog
# writes one: "199-", "199?", "1990s", "19--".
_DECADE_RE = re.compile(r"(?<!\d)(\d{3})(?:[-?u]|0s)")
_CENTURY_RE = re.compile(r"(?<!\d)(\d{2})(?:--|\?\?|uu)")


# --- Asking ---


@dataclass
class OpenLibraryResult:
    """What Open Library said of an ISBN.

    success: True if it answered, with an edition or with none.
    records: The edition, read as ``read_edition`` reads one, or nothing.
    error: Why there is no answer, when there is none.
    """

    success: bool
    records: list[dict] = field(default_factory=list)
    error: str = ""


def user_agent() -> str:
    """The User-Agent a request sends: the application's name, and the
    contact Open Library asks for when one is set."""
    contact = settings.OPEN_LIBRARY_CONTACT
    return f"{APPLICATION} ({contact})" if contact else APPLICATION


_turn = threading.Lock()
_next_request = 0.0


def _wait_for_a_turn() -> None:
    """Keep requests ``REQUEST_DELAY`` apart, whichever thread of this
    process makes them. The first in a while waits for nothing."""
    global _next_request
    with _turn:
        now = time.monotonic()
        start = max(now, _next_request)
        _next_request = start + REQUEST_DELAY
    if start > now:
        time.sleep(start - now)


def _ask(url: str, params: dict) -> tuple[dict | None, str]:
    """Open Library's answer at *url*, and "", or None and why there is
    no answer.

    An answer already cached is given without asking, and without
    waiting for a turn. Only an answer is cached: a JSON object, kept for
    a day when it is empty, which is how the books API says it has no
    such edition, and otherwise for 30 days.
    """
    cached = _response_cache.get(url, params)
    if cached is not None:
        return json.loads(cached), ""

    _wait_for_a_turn()
    try:
        response = httpx.get(
            url,
            params=params,
            headers={"User-Agent": user_agent()},
            timeout=TIMEOUT,
            follow_redirects=True,
        )
        response.raise_for_status()
    except httpx.ConnectTimeout:
        return None, f"No connection within {CONNECT_TIMEOUT}s"
    except httpx.TimeoutException:
        return None, f"Request timed out after {REQUEST_TIMEOUT}s"
    except httpx.HTTPStatusError as exc:
        return None, (
            f"HTTP {exc.response.status_code}: {exc.response.reason_phrase}"
        )
    except httpx.HTTPError as exc:
        return None, f"HTTP error: {exc}"

    try:
        answer = response.json()
    except ValueError:
        return None, "The response is not JSON"
    if not isinstance(answer, dict):
        return None, "The response is not a JSON object"
    _response_cache.set(
        url, params, response.text, ttl=ttl_for_count(len(answer))
    )
    return answer, ""


def look_up(isbn: str) -> OpenLibraryResult:
    """Ask Open Library for the edition with *isbn*.

    Nothing here raises for a request that fails: the result says why.
    An edition that cannot be read is logged and left out, as a
    catalog's record that cannot be read is.
    """
    found, error = _ask(
        BOOKS_API,
        {"bibkeys": f"ISBN:{isbn}", "format": "json", "jscmd": "data"},
    )
    if found is None:
        return OpenLibraryResult(success=False, error=error)
    # One ISBN was asked for, so an entry is the edition with it.
    book = next(iter(found.values()), None)
    if not isinstance(book, dict):
        return OpenLibraryResult(success=True)
    key = _EDITION_KEY_RE.fullmatch(str(book.get("key") or ""))
    if key is None:
        logger.warning("Open Library names no edition for ISBN %s", isbn)
        return OpenLibraryResult(success=True)

    edition, error = _ask(f"{BASE_URL}/books/{key[1]}.json", {})
    if edition is None:
        return OpenLibraryResult(success=False, error=error)
    try:
        record = read_edition(book, edition)
    except Exception:
        logger.exception("Skipping an edition that cannot be read")
        return OpenLibraryResult(success=True)
    # As a catalog's record with no title is.
    if not record["title"]:
        logger.warning("Skipping an edition with no title: %s", key[1])
        return OpenLibraryResult(success=True)
    return OpenLibraryResult(success=True, records=[record])


# --- Reading an edition ---


def _text(value) -> str:
    """*value* as one line of text, or "" for anything but text."""
    if not isinstance(value, str):
        return ""
    return unicodedata.normalize("NFC", " ".join(value.split()))


def _texts(values) -> list[str]:
    """The text in a list, once each, in its order."""
    if not isinstance(values, list):
        return []
    return unique(filter(None, map(_text, values)))


def publication_year(date: str | None) -> tuple[int | None, str]:
    """The year in an edition's date, and how much of it is known.

    The date is free text. A year is the one four-digit number in it.
    A date with two, such as a range or a year in two calendars, gives
    none, since it cannot say which the edition files by. Without one,
    a decade or a century not known to the year is read as a catalog
    writes it, "199-" or "19--", and stored as the first year of it.
    """
    text = date or ""
    years = set(_YEAR_RE.findall(text))
    if years:
        return (int(years.pop()), YEAR) if len(years) == 1 else (None, YEAR)
    if decade := _DECADE_RE.search(text):
        return int(decade[1]) * 10, DECADE
    if century := _CENTURY_RE.search(text):
        return int(century[1]) * 100, CENTURY
    return None, YEAR


def _language(languages) -> str | None:
    """The MARC code of the first language listed, which ends its key."""
    for language in languages if isinstance(languages, list) else []:
        if isinstance(language, dict):
            code = str(language.get("key") or "").rpartition("/")[2]
            return code if _LANGUAGE_CODE_RE.fullmatch(code) else None
    return None


def _extent(edition: dict) -> list[str]:
    """How many pages, as a physical description: the pagination as
    given, or else the count."""
    pagination = _TRAILING_MARK_RE.sub("", _text(edition.get("pagination")))
    if pagination:
        return [pagination]
    pages = edition.get("number_of_pages")
    if isinstance(pages, int) and not isinstance(pages, bool) and pages > 0:
        return [f"{pages} pages"]
    return []


def _series(edition: dict) -> tuple[str | None, str | None]:
    """The title and the number in the first series statement: ISBD
    sets the number off with " ; "."""
    statements = _texts(edition.get("series"))
    if not statements:
        return None, None
    title, _, number = statements[0].partition(" ; ")
    return title or None, number or None


def read_edition(book: dict, edition: dict) -> dict:
    """An Open Library edition as the dict ``sources.marc.parse_record``
    makes of a catalog's record, with the same keys.

    *book* is the books API's answer for it, and *edition* the edition's
    own record. The authors' names are read from *book*, and everything
    else from *edition*: the title and subtitle, the statement of
    responsibility, the edition statement, the publishers and places, the
    date, the pages, the language, the series, the ISBNs, the LCCN, the
    OCLC number, and the LC and Dewey classifications. Nothing else is
    read.
    Its subjects are left out, since they are not headings from a list of
    subjects.

    An author's name is as Open Library gives it, which is usually in
    direct order, with no role. Each publisher has every place given,
    since the edition does not pair them.

    Three keys carry what a catalog's record keeps in its MARC, which
    an edition has none of: ``control_number``, the edition's key, as in
    001; and ``year`` and ``year_precision``, read from its date by
    ``publication_year``, as in 008.
    """
    title, subtitle = (_text(edition.get(k)) for k in ("title", "subtitle"))
    places = _texts(edition.get("publish_places"))
    place = " ; ".join(places)
    isbns = unique(
        number
        for value in (
            *_texts(edition.get("isbn_13")),
            *_texts(edition.get("isbn_10")),
        )
        if (number := compact(value))
    )
    date = _text(edition.get("publish_date"))
    edition_statement = _EDITION_STOP_RE.sub(
        "", _text(edition.get("edition_name"))
    )
    year, precision = publication_year(date)
    series_title, series_volume = _series(edition)
    key = _EDITION_KEY_RE.fullmatch(str(edition.get("key") or book["key"]))
    authors = [
        author
        for author in book.get("authors") or []
        if isinstance(author, dict)
    ]

    return {
        "title": " : ".join(filter(None, (title, subtitle))) or None,
        "title_romanized": None,
        "volume_part_number": None,
        "volume_part_title": None,
        "statement_of_responsibility": (
            _text(edition.get("by_statement")) or None
        ),
        "authors": [
            {"name": name, "name_romanized": "", "roles": []}
            for name in unique(
                filter(None, (_text(a.get("name")) for a in authors))
            )
        ],
        "publishers": [
            {"name": name, "place": place}
            for name in _texts(edition.get("publishers"))
        ],
        "place": place or None,
        "date": date or None,
        "publication_statement": None,
        "edition": [edition_statement] if edition_statement else [],
        "physical_description": _extent(edition),
        "summary": [],
        "catalog_notes": [],
        "language": _language(edition.get("languages")),
        "isbns": [{"value": number, "qualifier": ""} for number in isbns],
        "invalid_isbns": [],
        "isbn": isbns[0] if isbns else None,
        "subjects": [],
        "lccn": next(iter(_texts(edition.get("lccn"))), None),
        "oclc": next(
            filter(
                None, map(oclc_number, _texts(edition.get("oclc_numbers")))
            ),
            None,
        ),
        "lc_classification": next(
            iter(_texts(edition.get("lc_classifications"))), None
        ),
        "dewey_classification": next(
            iter(_texts(edition.get("dewey_decimal_class"))), None
        ),
        "series_title": series_title,
        "series_volume": series_volume,
        "series_title_transcribed": series_title,
        "series_volume_transcribed": series_volume,
        "series_traced": None,
        "series_issn": None,
        "uniform_title": None,
        "related_works": [],
        "variant_titles": [],
        "host_item": None,
        "source_marc": None,
        "control_number": key[1] if key else None,
        "year": year,
        "year_precision": precision,
    }
