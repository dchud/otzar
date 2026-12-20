"""Search cascade engine and ISBN lookup for library catalogs.

Runs progressively broader CQL queries against NLI and LC catalogs,
stopping at the first query that returns results. Cascade definitions
are data structures, not hard-coded logic.
"""

import logging
from dataclasses import dataclass, field

from catalog.letters import words
from sources.marc import extract_marc_records, parse_record
from sources.normalize import normalize_publisher
from sources.sru import (
    SRUClient,
    SRUResult,
    cql_value,
    dnb_client,
    lc_client,
    nli_client,
)

logger = logging.getLogger(__name__)

# --- Cascade definitions ---

# Each entry: (step_name, CQL template string).
# Template placeholders: {title}, {place}, {date}, {publisher}, {title_romanized}.
# A step is skipped when any placeholder in its template is missing from metadata.
# Some placeholders are normalized before substitution: see _FIELD_NORMALIZERS.
# Each is filled with a quoted CQL string, so a template adds no quotes.

NLI_CASCADE: list[tuple[str, str]] = [
    (
        "title+place+date",
        "alma.title={title} AND alma.publisher_location={place} AND alma.main_pub_date={date}",
    ),
    (
        "title+publisher+date",
        "alma.title={title} AND alma.publisher={publisher} AND alma.main_pub_date={date}",
    ),
    (
        "title+place",
        "alma.title={title} AND alma.publisher_location={place}",
    ),
    (
        "title+publisher",
        "alma.title={title} AND alma.publisher={publisher}",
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
    """

    query_used: str = ""
    step: str = ""
    records: list[dict] = field(default_factory=list)
    total_hits: int = 0
    error: str = ""


# --- Internal helpers ---


def _extract_template_fields(template: str) -> list[str]:
    """Return placeholder names from a CQL template string."""
    import re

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


# Placeholders whose metadata value is cleaned before it goes into a
# CQL template. A publisher reaches the cascade in its title-page or
# MARC form, and exact-phrase matching against a catalog publisher
# index fails on the legal suffix and on display punctuation.
_FIELD_NORMALIZERS = {"publisher": normalize_publisher}


def _format_query(template: str, metadata: dict) -> str | None:
    """Format a CQL template with metadata values.

    Values for placeholders in :data:`_FIELD_NORMALIZERS` are normalized
    first; *metadata* itself is not modified.

    Returns None if any required placeholder is missing, or empty either
    in metadata or after normalization.
    """
    values = {}
    for f in _extract_template_fields(template):
        value = metadata.get(f)
        normalizer = _FIELD_NORMALIZERS.get(f)
        if normalizer is not None:
            value = normalizer(value)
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
    max_records: int = 20,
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


def search_nli(metadata: dict, max_records: int = 20) -> CascadeResult:
    """Search the National Library of Israel using the NLI cascade."""
    return run_cascade(
        nli_client, NLI_CASCADE, metadata, max_records=max_records
    )


def search_lc(metadata: dict, max_records: int = 20) -> CascadeResult:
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
    return {
        "NLI": _find(nli_client, f"alma.isbn={number}"),
        "LC": _find(lc_client, f"bath.isbn={number}"),
        "DNB": _find(
            dnb_client, f"dnb.num={number}", record_schema="MARC21-xml"
        ),
    }


def _find(client: SRUClient, query: str, **options) -> CascadeResult:
    """The records one query finds in one catalog."""
    result, total_hits, records = _ask(client, query, **options)
    return CascadeResult(
        query_used=query if records else "",
        records=records,
        total_hits=total_hits,
        error=result.error,
    )
