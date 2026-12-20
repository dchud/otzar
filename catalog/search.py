import logging
import re

from django.db import connection, transaction

from catalog import letters
from catalog.isbn import both_forms, compact, has_check_digit

logger = logging.getLogger(__name__)

FTS_TABLE = "catalog_fts"

# Columns fed straight from a text attribute on Record, mapped to the
# attribute they hold. Making another Record field searchable means
# adding one entry here: the table schema, the insert statement and the
# indexed values all follow from this mapping, so they cannot drift
# apart.
FTS_TEXT_COLUMNS = {
    "title": "title",
    "title_romanized": "title_romanized",
    "subtitle": "subtitle",
    "part_title": "volume_part_title",
    "place": "place_of_publication",
    "publication": "publication_statement",
    "notes": "notes",
    "provenance": "provenance",
    "bookplate": "bookplate_text",
    "dedication": "dedication_text",
    "stamp": "stamp_text",
}

# Columns assembled from related objects rather than a single attribute.
FTS_RELATED_COLUMNS = (
    "authors",
    "subjects",
    "publishers",
    "series",
    "identifiers",
)

# What to fetch along with records that are about to be indexed.
_INDEXED_RELATIONS = (
    "authors",
    "subjects",
    "publishers",
    "series",
    "external_identifiers",
)

# Columns derived from the other columns rather than from the record:
# what their words are also found by.
FTS_DERIVED_COLUMNS = ("other_forms",)

# The full column list, in the order the table declares them.
FTS_COLUMNS = (
    "record_id",
    *FTS_TEXT_COLUMNS,
    *FTS_RELATED_COLUMNS,
    *FTS_DERIVED_COLUMNS,
)

# bm25 weights by column; a column not listed weighs 1. Another form is
# a guess at the word, so a hit on one counts for half a hit on the text
# as written. That is what ranks a record carrying ספר above one carrying
# only הספר or מספר.
FTS_COLUMN_WEIGHTS = {"record_id": 0.0, "other_forms": 0.5}

# The words taken from one query. Each is looked up several ways, so a
# query of thousands would hold up everyone else's.
MAX_QUERY_WORDS = 32

# The letters Hebrew attaches to the front of a word (in, the, and, as,
# to, from, that). The tokenizer keeps them as part of the word, so a
# search for ספר does not reach הספר unless something strips them.
HEBREW_PARTICLES = "בהוכלמש"

# How many leading particles to strip -- ובספר carries two -- and how
# many letters a stripped word has to keep. The article on a two-letter
# noun is common (הרב, העם, הים), so two letters are enough to index;
# one is not, or הר would be indexed as ר.
MAX_PARTICLES = 2
MIN_STEM_LETTERS = 2

_HEBREW_LETTER_RE = re.compile("[\u05d0-\u05ea]")
_PARTICLE_RE = re.compile(f"^[{HEBREW_PARTICLES}](?=[\u05d0-\u05ea])")


def hebrew_stems(word):
    """Return the forms of a Hebrew word with its leading particles removed.

    Each form drops one more leading particle letter than the one
    before, up to ``MAX_PARTICLES``, and the series stops as soon as
    fewer than ``MIN_STEM_LETTERS`` letters would be left. A word that
    is not Hebrew, or does not begin with a particle letter, yields
    nothing.

    The rule cannot tell a particle from the first letter of the word:
    מספר (a number) is stripped to ספר (a book) just as הספר is. That is
    deliberate. A stripped form is only ever an extra way to match, so
    a wrong one costs a record a lower-ranked appearance in a result
    list, where a missing one costs it the search.
    """
    stems = []
    for _ in range(MAX_PARTICLES):
        stripped = _PARTICLE_RE.sub("", word, count=1)
        if stripped == word:
            break
        if len(_HEBREW_LETTER_RE.findall(stripped)) < MIN_STEM_LETTERS:
            break
        stems.append(stripped)
        word = stripped
    return stems


def _other_forms(values):
    """What the words of *values* are also found by, as text.

    Hebrew words without their particles, tied words closed up, and what
    follows an apostrophe. Each form appears once, whichever fields it
    came from. Numbers are not closed up: 1939-1945 is not a number.
    """
    forms = {}
    for value in values:
        words = letters.words(value)
        found = [stem for word in words for stem in hebrew_stems(word)]
        found += [
            word
            for word in letters.closed_up(value)
            if word not in words and not word.isdecimal()
        ]
        found += letters.after_apostrophes(value)
        forms.update(dict.fromkeys(found))
    return " ".join(forms)


def _table_columns():
    """Return the FTS table's columns, or an empty list if it has none."""
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA table_info({FTS_TABLE})")
        return [row[1] for row in cursor.fetchall()]


def _create_fts_table():
    """Create the FTS5 virtual table from the current column list."""
    columns = ",\n".join(
        f"{name} UNINDEXED" if name == "record_id" else name
        for name in FTS_COLUMNS
    )
    with connection.cursor() as cursor:
        cursor.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE} "
            f"USING fts5({columns})"
        )


def ensure_fts_table():
    """Create the FTS5 virtual table, rebuilding it if its shape is stale.

    The table is not a Django model, so its column list sits outside the
    migration system: a database keeps whatever columns its table was
    created with, and an insert supplying a different number of values
    fails. A table whose columns do not match the current list is
    therefore dropped, recreated and repopulated from the records
    themselves. That is what makes a change to the column list take
    effect on a catalog already in use, and not only in a database
    created from scratch.

    The shape is the only thing this can compare cheaply -- it runs
    ahead of every search, so it cannot go counting records. It does not
    notice a change to how words are read, which ``manage.py reindex``
    applies. And a table with the right columns and no rows looks
    exactly like one that is up to date. `reindex_all` is what keeps
    that state from arising: it recreates and fills the table in a
    single transaction, so an interruption between the two rolls back to
    the table that was working, which fails the comparison here and gets
    rebuilt on the next call.
    """
    if _table_columns() == list(FTS_COLUMNS):
        return
    reindex_all()


def _rebuild_fts_table():
    """Drop and recreate the FTS table, leaving it empty."""
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {FTS_TABLE}")
    _create_fts_table()


def _index_all_records():
    """Index every record in the catalog into an empty FTS table.

    A record the index cannot hold is skipped and reported rather than
    aborting the rebuild: the index serves discovery, and one record
    whose text the index chokes on should not cost the catalog its
    search. A rebuild that indexes nothing at all is a different
    failure -- systematic, not per-record -- so the first error is
    raised rather than swallowed.

    Returns ``(indexed, skipped)``: the number of records indexed and
    the ids of the ones that were not.
    """
    from catalog.models import Record

    indexed = 0
    skipped = []
    first_error = None

    for record in Record.objects.prefetch_related(*_INDEXED_RELATIONS).all():
        try:
            # A savepoint per record, so a database error rolls back to
            # a usable transaction instead of poisoning the rebuild.
            with transaction.atomic():
                index_record(record)
        except Exception as error:  # noqa: BLE001 - see below
            skipped.append(record.record_id)
            if first_error is None:
                first_error = error
            logger.warning(
                "Could not index record %s: %s", record.record_id, error
            )
        else:
            indexed += 1

    if skipped and not indexed:
        raise first_error

    return indexed, skipped


def _record_text(record):
    """The text one record is found by, as written, by column."""
    text = {
        column: getattr(record, attribute)
        for column, attribute in FTS_TEXT_COLUMNS.items()
    }
    related = {
        "authors": [
            name
            for author in record.authors.all()
            for name in (
                author.name,
                author.name_romanized,
                *map(str, author.variant_names),
            )
        ],
        "subjects": [
            heading
            for subject in record.subjects.all()
            for heading in (subject.heading, subject.heading_romanized)
        ],
        "publishers": [
            name
            for publisher in record.publishers.all()
            for name in (publisher.name, publisher.name_romanized)
        ],
        "series": [
            title
            for series in record.series.all()
            for title in (series.title, series.title_romanized)
        ],
        "identifiers": [
            identifier.value
            for identifier in record.external_identifiers.all()
        ],
    }
    for column in FTS_RELATED_COLUMNS:
        text[column] = " ".join(related[column])
    return text


def _row_values(record):
    """Return one record's indexed values, ordered to match FTS_COLUMNS."""
    text = _record_text(record)
    row = {
        column: " ".join(letters.words(value))
        for column, value in text.items()
    }
    row["record_id"] = record.record_id
    row["other_forms"] = _other_forms(text.values())
    return [row[column] for column in FTS_COLUMNS]


def index_record(record):
    """Add or update a record in the FTS index."""
    columns = ", ".join(FTS_COLUMNS)
    placeholders = ", ".join(["%s"] * len(FTS_COLUMNS))

    with connection.cursor() as cursor:
        cursor.execute(
            f"DELETE FROM {FTS_TABLE} WHERE record_id = %s", [record.record_id]
        )
        cursor.execute(
            f"INSERT INTO {FTS_TABLE} ({columns}) VALUES ({placeholders})",
            _row_values(record),
        )


def remove_from_index(record_id):
    """Remove a record from the FTS index."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"DELETE FROM {FTS_TABLE} WHERE record_id = %s", [record_id]
        )


def _phrase(words):
    """*words* next to each other, as FTS5 syntax."""
    return f'"{" ".join(words)}"'


def _match_group(piece):
    """Return the alternatives one run of tied words may match, as FTS5
    syntax. Most runs are a single word.

    The words as written, next to each other, whole and as a prefix:
    FTS5's ranking does not tell a whole word from a longer one, so a
    record carrying the longer word several times would outrank the
    record carrying the word itself. Asking for both lets the whole-word
    record score on two phrases and come first.

    Then the other ways it may be written, whole only: closed up, which
    is also how a number typed with hyphens is stored; an ISBN in its
    other length; and without a Hebrew particle. A prefix would turn
    these into broad searches: U.S. would match "using", and במדבר, the
    book of Numbers, which strips to דבר, would match דברים,
    Deuteronomy.
    """
    closed = "".join(piece)
    first, *rest = piece
    written = _phrase(piece)
    alternatives = [
        written,
        written + "*",
        _phrase([closed]),
        *(_phrase([form]) for form in both_forms(closed)),
        *(_phrase([stem, *rest]) for stem in hebrew_stems(first)),
    ]
    return "(" + " OR ".join(dict.fromkeys(alternatives)) + ")"


def _sanitize_query(query):
    """Turn a query string into an FTS5 MATCH expression, or None.

    Every word has to match, each by the alternatives `_match_group`
    builds, up to `MAX_QUERY_WORDS` of them. Only letters and numbers
    reach the expression, so nothing typed is read as FTS5 syntax. An
    ISBN can also be typed with spaces in it.
    """
    pieces, room = [], MAX_QUERY_WORDS
    for piece in letters.pieces(query):
        if room <= 0:
            break
        pieces.append(piece[:room])
        room -= len(piece)
    if not pieces:
        return None
    expression = " AND ".join(dict.fromkeys(map(_match_group, pieces)))
    isbn = compact(query)
    if len(pieces) > 1 and isbn and has_check_digit(isbn):
        expression = f"({expression}) OR {_match_group([isbn])}"
    return expression


def _rank_expression():
    """Return the bm25 call that scores a row, with the column weights."""
    weights = ", ".join(
        repr(float(FTS_COLUMN_WEIGHTS.get(column, 1.0)))
        for column in FTS_COLUMNS
    )
    return f"bm25({FTS_TABLE}, {weights})"


def search(query, limit=50):
    """Search the FTS index. Returns a list of (record_id, rank) tuples.

    Lower rank is better, as with FTS5's own ``rank`` column. A limit of
    None returns every match.
    """
    ensure_fts_table()
    if not query or not query.strip():
        return []

    sanitized = _sanitize_query(query)
    if not sanitized:
        return []

    # SQLite reads a negative LIMIT as no limit at all.
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT record_id, {_rank_expression()} AS score
            FROM {FTS_TABLE}
            WHERE {FTS_TABLE} MATCH %s
            ORDER BY score
            LIMIT %s
            """,
            [sanitized, -1 if limit is None else limit],
        )
        return cursor.fetchall()


def ranked_record_ids(query):
    """Every record id the query matches, best match first."""
    return [record_id for record_id, _ in search(query, limit=None)]


def filter_matching(records, query):
    """Narrow a Record queryset to the records the query matches.

    The match runs inside the database as a subquery, so it holds
    however many records match. A query with no word to match matches
    nothing.
    """
    from django.db.models.expressions import RawSQL

    ensure_fts_table()
    sanitized = _sanitize_query(query)
    if not sanitized:
        return records.none()
    return records.filter(
        record_id__in=RawSQL(
            f"SELECT record_id FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH %s",
            [sanitized],
        )
    )


def search_records(query, limit=50):
    """Search and return Record instances, ordered by relevance."""
    from catalog.models import Record

    results = search(query, limit)
    if not results:
        return Record.objects.none()

    record_ids = [r[0] for r in results]
    records = Record.objects.filter(record_id__in=record_ids)

    id_to_rank = {r[0]: r[1] for r in results}
    return sorted(records, key=lambda r: id_to_rank.get(r.record_id, 0))


def reindex_all():
    """Rebuild the entire FTS index from all records, in one transaction.

    Returns ``(indexed, skipped)``: the number of records indexed and
    the ids of the ones that were not.
    """
    with transaction.atomic():
        _rebuild_fts_table()
        return _index_all_records()


def reindex_records(record_ids):
    """Bring the index into line with the named records.

    Each id is reindexed from the record that holds it, or dropped from
    the index if no record holds it any more. One call therefore covers
    an edit, a delete, and a change to an author, subject, publisher or
    series whose text the record's index entry is built from.
    """
    from catalog.models import Record

    record_ids = list(dict.fromkeys(record_ids))
    if not record_ids:
        return

    ensure_fts_table()
    records = {
        record.record_id: record
        for record in Record.objects.filter(
            record_id__in=record_ids
        ).prefetch_related(*_INDEXED_RELATIONS)
    }
    for record_id in record_ids:
        record = records.get(record_id)
        if record is None:
            remove_from_index(record_id)
        else:
            index_record(record)
