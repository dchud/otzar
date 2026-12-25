"""Searching the catalogs in ``sources.catalogs``: for the book a title
page names, and for an ISBN, which Open Library is asked for when no
catalog has it.

A title search puts broader and broader CQL queries to a catalog and
stops at the first that returns records. The queries are the steps in the
catalog's entry.

A catalog that could not be reached, or Open Library, is not asked again
for ``NOT_ASKED_FOR`` seconds, except by a search again. It is remembered
in the default cache, which the worker processes share.
"""

import logging
import re
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from django.core.cache import cache

from catalog.letters import words
from sources.catalogs import (
    OPEN_LIBRARY,
    Catalog,
    Source,
    Steps,
    in_use,
    searched_by_title,
)
from sources.marc import extract_marc_records, parse_record
from sources.normalize import page_years, publisher_words, set_title
from sources.openlibrary import look_up
from sources.sru import (
    SRUClient,
    SRUResult,
    client_for,
    cql_value,
)

logger = logging.getLogger(__name__)

# How many records one query asks for. It is the most that the National
# Library of Israel gives at once, and what it gives is in no useful
# order: the best of them are picked out afterwards.
MAX_RECORDS = 50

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
    unreachable: True when a query found that the catalog could not be
        reached, which ended the search there.
    not_asked: True when the catalog was not asked, because it could not
        be reached in the last five minutes. It is then unreachable, and its error
        says so.
    also: Further searches whose records are among these, in the order they
        were made.
    """

    query_used: str = ""
    step: str = ""
    records: list[dict] = field(default_factory=list)
    total_hits: int = 0
    error: str = ""
    unreachable: bool = False
    not_asked: bool = False
    also: list["CascadeResult"] = field(default_factory=list)


# --- Internal helpers ---


def _extract_template_fields(template: str) -> list[str]:
    """Return placeholder names from a CQL template string."""
    return re.findall(r"\{(\w+)\}", template)


def _in_latin(metadata: dict) -> dict:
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
    client: SRUClient, query: str, max_records: int = MAX_RECORDS
) -> tuple[SRUResult, int, list[dict]]:
    """Put one query to a catalog: its answer, how many records it says
    it has, and the ones it gave.

    Nothing here raises. One catalog's trouble, or one record that cannot
    be read, costs what the others found nothing. A record with no title
    statement (245), which MARC requires, is left out: added, it would
    make a record with no title.
    """
    try:
        result = client.search(query, max_records=max_records)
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
            record = parse_record(marc_record)
        except Exception:
            logger.exception("Skipping a record that cannot be read")
            continue
        if record["title"]:
            records.append(record)
        else:
            logger.warning("Skipping a record with no title from %s", query)
    return result, total_hits, records


def run_cascade(
    client: SRUClient,
    cascade: Steps,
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
    step produces results, with the error if a query went unanswered, and
    marked unreachable if that query found the catalog could not be reached.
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
                return CascadeResult(error=error, unreachable=True)

    return CascadeResult(error=error)


# --- Catalogs that could not be reached ---

# How long a catalog that could not be reached is left alone, in seconds.
# The searches made meanwhile answer for it at once, rather than each
# wait out its silence again.
NOT_ASKED_FOR = 5 * 60


def _unreachable_key(catalog: Source) -> str:
    return f"catalog-unreachable:{catalog.code}"


def _lately_unreachable(catalog: Source) -> bool:
    """Whether *catalog* could not be reached less than
    ``NOT_ASKED_FOR`` seconds ago. Trouble reading the cache counts as
    no."""
    try:
        return cache.get(_unreachable_key(catalog)) is not None
    except Exception:
        logger.exception("Could not tell whether %s answers", catalog.code)
        return False


def _remember(catalog: Source, answer: CascadeResult) -> None:
    """Remember whether *catalog* could be reached, as *answer* found.

    It is remembered as unreachable only when it gave no records. One
    that found the book and then gave no answer to a later query of the
    same search, such as the one for the set a volume of the Talmud is
    part of, was reached. Any other answer forgets it: the catalog
    answered, or no query was put to it. Forgetting it then costs at
    most one more try.
    """
    key = _unreachable_key(catalog)
    try:
        if answer.unreachable and not answer.records:
            cache.set(key, True, NOT_ASKED_FOR)
            logger.warning(
                "Not asking %s for %d seconds, except to search again",
                catalog.code,
                NOT_ASKED_FOR,
            )
        else:
            cache.delete(key)
    except Exception:
        logger.exception("Could not remember how %s answered", catalog.code)


def _not_asked() -> CascadeResult:
    """The answer for a catalog that is not asked, because it could not
    be reached in the last five minutes."""
    return CascadeResult(
        error="Not asked: it could not be reached in the last five minutes",
        unreachable=True,
        not_asked=True,
    )


# --- Asking every catalog ---


# Told of each catalog as a search asks it, with no answer yet, and again
# when it answers, with what it found: for a page to show while it waits.
# One that is not asked is told of once, with its answer.
Progress = Callable[[Source, CascadeResult | None], None]


def _tell(progress: Progress | None, catalog, answer) -> None:
    """Tell *progress* of *catalog*. What it does with that cannot cost
    the search anything."""
    if progress is None:
        return
    try:
        progress(catalog, answer)
    except Exception:
        logger.exception("Could not record how %s answered", catalog.code)


def _at_once(
    catalogs: Iterable[Source],
    ask: Callable[[Source], CascadeResult],
    progress: Progress | None = None,
    again: bool = False,
) -> dict[str, CascadeResult]:
    """*ask* each of *catalogs* at the same time: what each found, by its
    code, in the order given. *progress* hears of each as it is asked
    and as it answers. Open Library is asked as a catalog is.

    A catalog that could not be reached in the last five minutes is answered for
    at once, as not asked, unless this is a search *again*, which asks
    every catalog. Whether each one asked could be reached is remembered
    for the searches after it.
    """
    catalogs = list(catalogs)
    answers = {
        c.code: _not_asked()
        for c in catalogs
        if not again and _lately_unreachable(c)
    }
    for catalog in catalogs:
        _tell(progress, catalog, answers.get(catalog.code))

    def asked(catalog: Catalog) -> CascadeResult:
        answer = ask(catalog)
        _remember(catalog, answer)
        _tell(progress, catalog, answer)
        return answer

    to_ask = [c for c in catalogs if c.code not in answers]
    if to_ask:
        with ThreadPoolExecutor(len(to_ask)) as pool:
            answers |= zip(
                (c.code for c in to_ask), pool.map(asked, to_ask), strict=True
            )
    return {c.code: answers[c.code] for c in catalogs}


# --- Title search ---


def title_search(
    metadata: dict, progress: Progress | None = None, again: bool = False
) -> dict[str, CascadeResult]:
    """Look for the book a title page names: what each catalog found, by
    its code. A search *again* asks even a catalog that could not be
    reached in the last five minutes."""
    return _at_once(
        searched_by_title(),
        lambda catalog: search_catalog(catalog, metadata),
        progress,
        again,
    )


def search_catalog(catalog: Catalog, metadata: dict) -> CascadeResult:
    """Search one catalog for the book *metadata* names, and for the set
    it is part of when it is a volume of the Talmud.

    The set is not asked for when the catalog could not be reached for
    the book: that search would wait out the same silence.
    """
    if catalog.latin_only:
        metadata = _in_latin(metadata)
    client = client_for(catalog)
    result = run_cascade(client, catalog.title_steps, metadata)
    whole = set_title(metadata)
    if result.unreachable or not whole or whole == metadata.get("title"):
        return result
    for step in catalog.set_steps:
        found = run_cascade(client, [step], {**metadata, "title": whole})
        _add(result, found)
        if found.total_hits <= len(found.records):
            break
    return result


def _add(result: CascadeResult, found: CascadeResult) -> None:
    """Put the records of *found* with those of *result*, once each.

    The two together could not be searched only if neither found a
    record and a query of one of them went unanswered.
    """
    if found.records:
        result.also.append(found)
        result.records += [
            record for record in found.records if record not in result.records
        ]
    result.error = "" if result.records else result.error or found.error
    result.unreachable = result.unreachable or found.unreachable


# --- ISBN lookup ---


def isbn_lookup(
    isbn: str, progress: Progress | None = None, again: bool = False
) -> dict[str, CascadeResult]:
    """Look up an ISBN: what each catalog asked found, by its code.

    The catalogs of last resort are asked when none of the others has it,
    and Open Library when no catalog has it. *progress* hears of each
    only when it is asked.
    One catalog failing does not lose what the others found; its result
    says what went wrong. A search *again* asks even a catalog that could
    not be reached in the last five minutes.
    """

    def ask(catalog: Catalog) -> CascadeResult:
        query = f"{catalog.isbn_index}={cql_value(isbn)}"
        result, total_hits, records = _ask(client_for(catalog), query)
        return CascadeResult(
            query_used=query if records else "",
            records=records,
            total_hits=total_hits,
            error=result.error,
            unreachable=not (result.success or result.refused),
        )

    found = {}
    for sources, asking in (
        ([c for c in in_use() if not c.last_resort], ask),
        ([c for c in in_use() if c.last_resort], ask),
        ([OPEN_LIBRARY], lambda _: _from_open_library(isbn)),
    ):
        found |= _at_once(sources, asking, progress, again)
        if any(answer.records for answer in found.values()):
            break
    return found


def _from_open_library(isbn: str) -> CascadeResult:
    """What Open Library has for *isbn*, as a catalog's result. Nothing
    here raises: trouble of any kind is an answer that did not come."""
    try:
        answer = look_up(isbn)
    except Exception:
        logger.exception("Search failed: Open Library for ISBN %s", isbn)
        return CascadeResult(error="The search failed", unreachable=True)
    if not answer.success:
        logger.warning(
            "No answer to Open Library for ISBN %s: %s", isbn, answer.error
        )
    return CascadeResult(
        records=answer.records,
        total_hits=len(answer.records),
        error=answer.error,
        unreachable=not answer.success,
    )
