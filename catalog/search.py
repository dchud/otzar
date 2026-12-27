import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from django.db import connection, transaction

from catalog import letters, sounds, spellings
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
    "responsibility": "statement_of_responsibility",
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

# Columns derived from the other columns rather than from the record.
# The first two are what their words are also found by: the same words
# written another way, and the guesses (see `_other_forms`). The third
# has, for each word of the text and of those other forms, what stands
# for how it sounds (see catalog.sounds), in the order of the text. The
# fourth has the same words as the record writes them, place for place
# with the third, so that a page can name the spellings a search found.
FTS_DERIVED_COLUMNS = ("same_words", "stems", "sounds", "written")

# Columns that are kept and not searched.
FTS_UNINDEXED_COLUMNS = ("record_id", "written")

# Columns whose words have no other spelling.
_WITHOUT_SOUNDS = ("identifiers",)

# The full column list, in the order the table declares them.
FTS_COLUMNS = (
    "record_id",
    *FTS_TEXT_COLUMNS,
    *FTS_RELATED_COLUMNS,
    *FTS_DERIVED_COLUMNS,
)

# bm25 weights by column; a column not listed weighs 1. bm25 orders the
# records that matched in the same way (see `Query`), and among those a
# hit on a stem, which is a guess at the word, counts for half a hit on
# the word itself.
FTS_COLUMN_WEIGHTS = {"record_id": 0.0, "stems": 0.5, "written": 0.0}

# The columns that hold a record's words as it writes them or as the
# same words written another way, as an FTS5 column filter: all but the
# guesses and the sounds.
_SAME_WORD_COLUMNS = "- {stems sounds}"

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
    """What the words of *values* are also found by, in the order found:
    for each, how it is written and whether it is the same word.

    The same words are written another way: tied words closed up, and
    what follows an apostrophe. Numbers are not closed up: 1939-1945 is
    not a number. The rest are guesses: Hebrew words without their
    particles, which may be wrong (see `hebrew_stems`). Each form
    appears once, whichever fields it came from, and one found both ways
    is the same word.
    """
    forms, same = {}, set()
    for value in values:
        runs = letters.runs(value)
        words = [word for _, run in runs for word, _ in run]
        found = [
            (stem, stem, False)
            for word in words
            for stem in hebrew_stems(word)
        ]
        for written, run in runs:
            word = "".join(word for word, _ in run)
            if word not in words and not word.isdecimal():
                found.append((word, written, True))
        found += [
            (word, word, True) for word in letters.after_apostrophes(value)
        ]
        for word, written, is_same in found:
            forms.setdefault(word, written)
            if is_same:
                same.add(word)
    return {word: (written, word in same) for word, written in forms.items()}


def _sounds(values):
    """What stands for each word of *values* and of their other forms by
    how it sounds, and those words as written, place for place. Each
    stands as `sounds.place` reads it as written."""
    written = [
        word
        for value in values
        for _, words in letters.as_written(value)
        for word in words
    ]
    written += [form for form, _ in _other_forms(values).values()]
    places = [sounds.place(word) or sounds.NO_KEY for word in written]
    return " ".join(places), " ".join(written)


def _table_columns():
    """Return the FTS table's columns, or an empty list if it has none."""
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA table_info({FTS_TABLE})")
        return [row[1] for row in cursor.fetchall()]


def _create_fts_table():
    """Create the FTS5 virtual table from the current column list."""
    columns = ",\n".join(
        f"{name} UNINDEXED" if name in FTS_UNINDEXED_COLUMNS else name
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
    forms = _other_forms(text.values()).items()
    row["same_words"] = " ".join(word for word, (_, same) in forms if same)
    row["stems"] = " ".join(word for word, (_, same) in forms if not same)
    row["sounds"], row["written"] = _sounds(
        [text[column] for column in text if column not in _WITHOUT_SOUNDS]
    )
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


def _same_word(piece):
    """The ways one run of tied words is the same word, as FTS5 phrases:
    as typed, closed up, which is also how a number typed with hyphens
    is stored, and an ISBN in its other length."""
    closed = "".join(piece)
    return list(
        dict.fromkeys(
            [
                _phrase(piece),
                _phrase([closed]),
                *(_phrase([form]) for form in both_forms(closed)),
            ]
        )
    )


def _match_group(piece):
    """Return the alternatives one run of tied words may match, as FTS5
    syntax. Most runs are a single word.

    The words as written, next to each other, whole and as a prefix.
    The prefix alone finds both. The whole word is asked for as well
    because bm25 does not tell it from a longer one: a record carrying
    it scores on two phrases, which counts among the records that
    `Query` puts in one kind of match.

    Then the other ways it may be written, whole only: the same word
    written another way (see `_same_word`), and without a Hebrew
    particle. A prefix would turn these into broad searches: U.S. would
    match "using", and במדבר, the book of Numbers, which strips to דבר,
    would match דברים, Deuteronomy.
    """
    first, *rest = piece
    written = _phrase(piece)
    alternatives = [
        written,
        written + "*",
        *_same_word(piece),
        *(_phrase([stem, *rest]) for stem in hebrew_stems(first)),
    ]
    return "(" + " OR ".join(dict.fromkeys(alternatives)) + ")"


def _kind_terms(piece):
    """What one run of tied words matches in each of the better kinds of
    match (see `Query`), as FTS5 syntax: the same word, whole, and the
    same word as the start of a longer one."""
    same = _same_word(piece)
    return (
        f"{_SAME_WORD_COLUMNS} : ({' OR '.join(same)})",
        f"{_SAME_WORD_COLUMNS} : ({' OR '.join(f'{p}*' for p in same)})",
    )


@dataclass(frozen=True)
class Query:
    """What somebody typed, read for FTS5.

    ``typed`` matches the records that have every word as typed, in any
    of the ways `_match_group` gives. ``every`` matches those and the
    records that have another spelling of one word or more. The two are
    the same when no word has one.

    ``kinds`` narrows ``typed`` to the better kinds of match, best
    first: the records that have every word as typed, whole, and those
    that have every word as typed or as the start of a longer word.
    Here the word typed takes in the same word written another way (see
    `_same_word`), and a record's words take in its ``same_words``, so a
    record that writes the word with a hyphen or an apostrophe inside
    it, or closed up, has it as typed. The rest of ``typed`` have a word
    found only by taking a Hebrew particle off it, in the record or in
    the query. So a record is of the kind of its weakest word.
    """

    typed: str
    every: str
    kinds: tuple = ()
    # What the other spellings stand as in the index, and the words they
    # are other spellings of.
    places: frozenset = frozenset()
    words: frozenset = frozenset()

    @property
    def has_others(self):
        return self.every != self.typed


def _other_phrases(piece, listed):
    """What *piece*, a run of tied words, is searched by in the index of
    sounds: the key of each word, and one at a time the other words that
    *listed* has for it. Nothing when no word has a key or is listed.

    The piece is taken as typed, without a Hebrew particle, and closed
    up, as `_match_group` takes it.
    """
    first, *rest = piece
    phrases = {}
    for words in (
        piece,
        *([stem, *rest] for stem in hebrew_stems(first)),
        ["".join(piece)],
    ):
        places = [sounds.place(word) for word in words]
        if any(not place.startswith(sounds.NO_KEY) for place in places):
            phrases[tuple(places)] = None
        for at, place in enumerate(places):
            for other in listed.get(place, ()):
                phrases[(*places[:at], other, *places[at + 1 :])] = None
    return list(phrases)


def read_query(query):
    """Read a query string for FTS5, or return None when it has no word.

    Every word has to match, each by the alternatives `_match_group`
    builds, up to `MAX_QUERY_WORDS` of them. Only letters and numbers
    reach the expression, so nothing typed is read as FTS5 syntax. An
    ISBN can also be typed with spaces in it.
    """
    pieces, room = [], MAX_QUERY_WORDS
    for piece, heard in zip(
        letters.pieces(query), letters.pieces(sounds.het_as_kh(query))
    ):
        if room <= 0:
            break
        pieces.append((piece[:room], heard[:room]))
        room -= len(piece)
    if not pieces:
        return None

    listed = spellings.listed()
    typed, every, places, words = {}, {}, set(), set()
    kinds = ({}, {})
    for piece, heard in pieces:
        as_typed = f"- sounds : {_match_group(piece)}"
        typed[as_typed] = None
        for kind, term in zip(kinds, _kind_terms(piece)):
            kind[term] = None
        phrases = _other_phrases(heard, listed)
        if phrases:
            others = " OR ".join(map(_phrase, phrases))
            every[f"({as_typed} OR sounds : ({others}))"] = None
            places.update(place for phrase in phrases for place in phrase)
        else:
            every[as_typed] = None
        words.update(piece, ["".join(piece)], hebrew_stems(piece[0]))

    typed, every = " AND ".join(typed), " AND ".join(every)
    kinds = [" AND ".join(kind) for kind in kinds]
    isbn = compact(query)
    if len(pieces) > 1 and isbn and has_check_digit(isbn):
        as_isbn = f"- sounds : {_match_group([isbn])}"
        typed, every = f"({typed}) OR {as_isbn}", f"({every}) OR {as_isbn}"
        kinds = [
            f"({kind}) OR {term}"
            for kind, term in zip(kinds, _kind_terms([isbn]))
        ]
    return Query(
        typed,
        every,
        kinds=tuple(kinds),
        places=frozenset(places),
        words=frozenset(words),
    )


def _rank_expression():
    """Return the bm25 call that scores a row, with the column weights."""
    weights = ", ".join(
        repr(float(FTS_COLUMN_WEIGHTS.get(column, 1.0)))
        for column in FTS_COLUMNS
    )
    return f"bm25({FTS_TABLE}, {weights})"


def _kind_expression(count):
    """The SQL that gives a row its kind of match by *count* expressions,
    each a parameter, best first: the number of the first it matches, or
    *count* when it matches none."""
    if not count:
        return "0"
    cases = " ".join(
        f"WHEN rowid IN (SELECT rowid FROM {FTS_TABLE} "
        f"WHERE {FTS_TABLE} MATCH %s) THEN {kind}"
        for kind in range(count)
    )
    return f"CASE {cases} ELSE {count} END"


def _ranked(expression, kinds=()):
    """The (record_id, rank) of every row *expression* matches, best
    first.

    A rank is a pair, lower better in each: the kind of match, which is
    the number of the first of *kinds* the row matches, or the number of
    kinds when it matches none; and bm25's score, which orders the rows
    of one kind.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT record_id, {_kind_expression(len(kinds))} AS kind,
                {_rank_expression()} AS score
            FROM {FTS_TABLE}
            WHERE {FTS_TABLE} MATCH %s
            ORDER BY kind, score
            """,
            [*kinds, expression],
        )
        return [
            (record_id, (kind, score))
            for record_id, kind, score in cursor.fetchall()
        ]


@dataclass
class Found:
    """What a query matches, as (record_id, rank), the best of each group
    first: the records that have the words as typed, and the rest, which
    have another spelling of one word or more."""

    typed: list = field(default_factory=list)
    others: list = field(default_factory=list)


def find(query):
    """Every record *query*, as `read_query` gives it, matches."""
    if query is None:
        return Found()
    ensure_fts_table()
    found = Found(_ranked(query.typed, query.kinds))
    if query.has_others:
        # Each of these has a word found only by another spelling, which
        # is a weaker match than any in ``typed``, so they are all of one
        # kind and bm25 alone orders them.
        typed = {record_id for record_id, _ in found.typed}
        found.others = [
            row for row in _ranked(query.every) if row[0] not in typed
        ]
    return found


def search(text, limit=50):
    """Search the FTS index for *text*. Returns a list of (record_id,
    rank) tuples.

    The records with the words as typed come first and those with another
    spelling after them, whatever their ranks. Within each, they are in
    order of rank, the lowest first (see `_ranked`). A limit of None
    returns every match.
    """
    found = find(read_query(text))
    return [*found.typed, *found.others][:limit]


def filter_matching(records, query):
    """Narrow a Record queryset to the records *query*, as `read_query`
    gives it, matches in any spelling.

    The match runs inside the database as a subquery, so it holds
    however many records match. A query with no word to match matches
    nothing.
    """
    from django.db.models.expressions import RawSQL

    if query is None:
        return records.none()
    ensure_fts_table()
    return records.filter(
        record_id__in=RawSQL(
            f"SELECT record_id FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH %s",
            [query.every],
        )
    )


def search_records(text, limit=50):
    """Search and return Record instances, in the order of `search`."""
    from catalog.models import Record

    record_ids = [record_id for record_id, _ in search(text, limit)]
    records = Record.objects.in_bulk(record_ids, field_name="record_id")
    return [records[each] for each in record_ids if each in records]


def _read_alike(written):
    """*written* as it is compared: without capitals, marks and ties."""
    return "".join(letters.words(written))


def words_heard(expression, places):
    """For each record *expression* matches, the words in it that are in
    *places*: yields (record_id, {word: the word as written})."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT record_id, sounds, written
            FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH %s
            """,
            [expression],
        )
        for record_id, heard, written in cursor:
            yield (
                record_id,
                {
                    _read_alike(word): word
                    for place, word in zip(
                        (heard or "").split(" "), (written or "").split(" ")
                    )
                    if place in places
                },
            )


def _as_headed(word):
    """*word* with a capital, as a name or a title has it."""
    return word[:1].upper() + word[1:]


class Spellings:
    """Spellings met in records: how many records have each, and the way
    each is written most often."""

    def __init__(self):
        self._records = Counter()
        self._written = defaultdict(Counter)

    def add(self, word, written):
        self._records[word] += 1
        self._written[word][_as_headed(written)] += 1

    def commonest(self):
        """Each as written, the one in most records first."""
        ordered = sorted(self._records.items(), key=lambda n: (-n[1], n[0]))
        return [
            self._written[word].most_common(1)[0][0] for word, _ in ordered
        ]


def other_spellings(query, record_ids):
    """The spellings other than the typed ones that *query* found in the
    records *record_ids*, the commonest first."""
    met = Spellings()
    wanted = set(record_ids)
    if wanted and query.has_others:
        others = f"({query.every}) NOT ({query.typed})"
        for record_id, words in words_heard(others, query.places):
            if record_id not in wanted:
                continue
            for word, written in words.items():
                if word not in query.words:
                    met.add(word, written)
    return met.commonest()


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
