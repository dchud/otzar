"""Search cascade engine and ISBN lookup for library catalogs.

Runs progressively broader CQL queries against NLI and LC catalogs,
stopping at the first query that returns results. Cascade definitions
are data structures, not hard-coded logic.
"""

import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from catalog.letters import words
from sources.marc import extract_marc_records, parse_record
from sources.normalize import page_years, publisher_words, set_title
from sources.sru import (
    SRUClient,
    SRUResult,
    cql_value,
    dnb_client,
    lc_client,
    nli_client,
)

logger = logging.getLogger(__name__)

# How many records one query asks for. It is the most that the National
# Library of Israel gives at once, and what it gives is in no useful
# order: the best of them are picked out afterwards.
MAX_RECORDS = 50

# --- Cascade definitions ---

# Each entry: (step_name, CQL template string).
# Template placeholders: {title}, {place}, {date}, {publisher}, {title_romanized}.
# A step is skipped when any placeholder in its template is missing from metadata.
# Each is filled with a quoted CQL string, so a template adds no quotes. How a
# publisher and a date are filled is in _format_query.
#
# A date comes last in its template: the National Library of Israel refuses a
# query with two years in it that goes on after them.

# The publisher comes before the place, because most Hebrew books are from one
# of a few cities.
NLI_CASCADE: list[tuple[str, str]] = [
    (
        "title+publisher+date",
        "alma.title={title} AND alma.publisher all {publisher} AND alma.main_pub_date={date}",
    ),
    (
        "title+place+date",
        "alma.title={title} AND alma.publisher_location={place} AND alma.main_pub_date={date}",
    ),
    (
        "title+publisher",
        "alma.title={title} AND alma.publisher all {publisher}",
    ),
    (
        "title+place",
        "alma.title={title} AND alma.publisher_location={place}",
    ),
    (
        "title+date",
        "alma.title={title} AND alma.main_pub_date={date}",
    ),
    (
        "keywords+date",
        "alma.all_for_ui={title} AND alma.main_pub_date={date}",
    ),
    (
        "title",
        "alma.title={title}",
    ),
]

# A set is asked for without its year first: a catalog files it under the year
# of its first volume, and the one in hand can be a later one. The year narrows
# a list too long to be given whole.
SET_PUBLISHER = (
    "set+publisher",
    "alma.title={title} AND alma.publisher all {publisher}",
)
SET_PUBLISHER_DATE = (
    "set+publisher+date",
    SET_PUBLISHER[1] + " AND alma.main_pub_date={date}",
)

# The Library of Congress reads plain Latin letters only: see _for_lc.
LC_CASCADE: list[tuple[str, str]] = [
    (
        "romanized_title+date",
        "dc.title={title_romanized} AND dc.date={date}",
    ),
    (
        "title+date",
        "dc.title={title} AND dc.date={date}",
    ),
    (
        "romanized_title",
        "dc.title={title_romanized}",
    ),
    (
        "title",
        "dc.title={title}",
    ),
]


# --- Result type ---


@dataclass
class CascadeResult:
    """Result from running a search cascade.

    query_used: The CQL query that produced results (empty if none matched).
    step: Name of the cascade step that matched (empty if none matched).
    records: List of parsed bibliographic dicts from :func:`parse_record`.
    total_hits: Server-reported total hit count for the successful query.
    error: Why the catalog could not be searched, when no record was found
        and at least one query went unanswered.
    also: Further searches whose records are among these, in the order they
        were made.
    """

    query_used: str = ""
    step: str = ""
    records: list[dict] = field(default_factory=list)
    total_hits: int = 0
    error: str = ""
    also: list["CascadeResult"] = field(default_factory=list)


# --- Internal helpers ---


def _extract_template_fields(template: str) -> list[str]:
    """Return placeholder names from a CQL template string."""
    return re.findall(r"\{(\w+)\}", template)


def _for_lc(metadata: dict) -> dict:
    """*metadata* with its titles as the Library of Congress can read
    them: in plain Latin letters, or not at all.

    Its server takes no letter outside ASCII. A romanized title with its
    diacritics finds nothing there, and one in Hebrew script matches
    millions of records that have nothing to do with it. Its index drops
    the same signs, so "Hakshev" finds "Haḳshev".
    """
    plain = dict(metadata)
    for title in ("title", "title_romanized"):
        folded = " ".join(words(metadata.get(title) or ""))
        plain[title] = folded if folded.isascii() else ""
    return plain


# The clause of a template that asks for a date, and its index.
_DATE_CLAUSE_RE = re.compile(r"(\S+)=\{date\}")


def _asking_for(years: frozenset[int], template: str) -> str:
    """*template* with its date clause asking for any of *years*."""

    def clause(match):
        either = [f'{match[1]}="{year}"' for year in sorted(years)]
        return either[0] if len(either) == 1 else f"({' OR '.join(either)})"

    return _DATE_CLAUSE_RE.sub(clause, template)


def _format_query(template: str, metadata: dict) -> str | None:
    """Format a CQL template with metadata values.

    A publisher is asked for by the words catalogs agree on, and a date
    as each Gregorian year it can be. *metadata* itself is not modified.

    Returns None if any required placeholder is missing, or has nothing
    in it to ask for.
    """
    years = page_years(metadata.get("date"))
    if years:
        template = _asking_for(years, template)
    values = {}
    for f in _extract_template_fields(template):
        value = metadata.get(f)
        if f == "publisher":
            value = publisher_words(value)
        quoted = cql_value(value or "")
        if quoted == '""':
            return None
        values[f] = quoted
    return template.format(**values)


# --- Core engine ---


def _ask(
    client: SRUClient, query: str, **options
) -> tuple[SRUResult, int, list[dict]]:
    """Put one query to a catalog: its answer, how many records it says
    it has, and the ones it gave.

    Nothing here raises. One catalog's trouble, or one record that cannot
    be read, costs what the others found nothing.
    """
    try:
        result = client.search(query, **options)
        total_hits, marc_records = (
            extract_marc_records(result.data) if result.success else (0, [])
        )
    except Exception:
        logger.exception("Search failed: %s", query)
        return SRUResult(success=False, error="The search failed"), 0, []
    if not result.success:
        logger.warning("No answer to %s: %s", query, result.error)

    records = []
    for marc_record in marc_records:
        try:
            records.append(parse_record(marc_record))
        except Exception:
            logger.exception("Skipping a record that cannot be read")
    return result, total_hits, records


def run_cascade(
    client: SRUClient,
    cascade: list[tuple[str, str]],
    metadata: dict,
    max_records: int = MAX_RECORDS,
) -> CascadeResult:
    """Execute a search cascade against a single catalog.

    Iterates through *cascade* steps in order.  For each step, formats the
    CQL template with *metadata* values, skipping steps where a required
    field is missing.  Stops at the first step that returns at least one
    record, or at the first that finds the catalog cannot be reached, since
    every step left would wait out the same silence.  A query the catalog
    turns down does not stop it: the next one may be answered.

    Returns a :class:`CascadeResult` with the successful query, step name,
    parsed records, and total hit count.  Returns one with no records if no
    step produces results, and with the error if a query went unanswered.
    """
    error = ""
    for step_name, template in cascade:
        query = _format_query(template, metadata)
        if query is None:
            logger.debug("Cascade skip %s: missing fields", step_name)
            continue

        result, total_hits, records = _ask(
            client, query, max_records=max_records
        )
        if records:
            return CascadeResult(
                query_used=query,
                step=step_name,
                records=records,
                total_hits=total_hits,
            )
        if not result.success:
            error = result.error
            if not result.refused:
                break

    return CascadeResult(error=error)


# --- Convenience functions ---


def at_once(
    searches: dict[str, Callable[[], CascadeResult]],
) -> dict[str, CascadeResult]:
    """Make *searches*, one to a catalog, at the same time: what each
    found, by its code, in the order given."""
    with ThreadPoolExecutor(len(searches)) as pool:
        waiting = {code: pool.submit(s) for code, s in searches.items()}
        return {code: answer.result() for code, answer in waiting.items()}


def search_nli(
    metadata: dict, max_records: int = MAX_RECORDS
) -> CascadeResult:
    """Search the National Library of Israel using the NLI cascade, and
    for the set that a volume of the Talmud is part of."""
    result = run_cascade(
        nli_client, NLI_CASCADE, metadata, max_records=max_records
    )
    whole = set_title(metadata)
    if not whole or whole == metadata.get("title"):
        return result
    for step in (SET_PUBLISHER, SET_PUBLISHER_DATE):
        found = run_cascade(
            nli_client,
            [step],
            {**metadata, "title": whole},
            max_records=max_records,
        )
        _add(result, found)
        if found.total_hits <= len(found.records):
            break
    return result


def _add(result: CascadeResult, found: CascadeResult) -> None:
    """Put the records of *found* with those of *result*, once each."""
    result.error = result.error or found.error
    if not found.records:
        return
    result.also.append(found)
    result.records += [
        record for record in found.records if record not in result.records
    ]


def search_lc(metadata: dict, max_records: int = MAX_RECORDS) -> CascadeResult:
    """Search the Library of Congress using the LC cascade."""
    return run_cascade(
        lc_client, LC_CASCADE, _for_lc(metadata), max_records=max_records
    )


# --- ISBN lookup ---


def isbn_lookup(isbn: str) -> dict[str, CascadeResult]:
    """Look up an ISBN in each catalog: what each found, by its code.

    One catalog failing does not lose what the others found; its result
    says what went wrong.
    """
    number = cql_value(isbn)
    return at_once(
        {
            "NLI": lambda: _find(nli_client, f"alma.isbn={number}"),
            "LC": lambda: _find(lc_client, f"bath.isbn={number}"),
            "DNB": lambda: _find(
                dnb_client, f"dnb.num={number}", record_schema="MARC21-xml"
            ),
        }
    )


def _find(client: SRUClient, query: str, **options) -> CascadeResult:
    """The records one query finds in one catalog."""
    result, total_hits, records = _ask(client, query, **options)
    return CascadeResult(
        query_used=query if records else "",
        records=records,
        total_hits=total_hits,
        error=result.error,
    )
