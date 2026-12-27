"""The nearest words the catalog has, for a search that finds nothing.

They are found by `sounds.outline`, which is too loose to search by
without asking: it takes Sofer and Sefer for one word. So they are shown
as links, and the reader says which word was meant.
"""

from dataclasses import dataclass
from difflib import SequenceMatcher

from django.db import connection

from catalog import letters, search, sounds

MOST = 5
# The shortest outline to go by, and how much of two keys has to be the
# same, from 0 to 1.
MIN_OUTLINE = 3
MIN_LIKENESS = 0.7

# SQLite's list of the words in the index and the columns they are in.
_WORDS_TABLE = f"{search.FTS_TABLE}_words"


@dataclass
class Offer:
    """A search to try instead, and how many records it finds."""

    query: str
    count: int


def _keys_by_outline(wanted):
    """The keys in the index whose outline is in *wanted*, as {outline:
    [(key, how many records have it)]}."""
    by_outline = {outline: [] for outline in wanted}
    with connection.cursor() as cursor:
        cursor.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS temp.{_WORDS_TABLE} "
            f"USING fts5vocab('main', '{search.FTS_TABLE}', 'col')"
        )
        cursor.execute(
            f"SELECT term, doc FROM temp.{_WORDS_TABLE} "
            "WHERE col = 'sounds' AND term >= %s",
            # Past the words that have no key.
            ["a"],
        )
        for key, count in cursor:
            alike = by_outline.get(sounds.outline(key))
            if alike is not None:
                alike.append((key, count))
    return by_outline


def _nearest(keys, by_outline):
    """The keys in the index most like any of *keys*, the most alike
    first, and of those as alike the one in most records."""
    alike = {}
    for key in keys:
        for other, count in by_outline.get(sounds.outline(key), ()):
            likeness = SequenceMatcher(None, key, other).ratio()
            if likeness >= MIN_LIKENESS:
                alike[other] = max(alike.get(other, (0, 0)), (likeness, count))
    return sorted(alike, key=lambda key: alike[key], reverse=True)[:MOST]


def _written(key):
    """The spelling of *key* that most records have, or None when the
    index has no spelling beside it."""
    met = search.Spellings()
    for _, words in search.words_heard(f'sounds : "{key}"', {key}):
        for word, written in words.items():
            met.add(word, written)
    return next(iter(met.commonest()), None)


def _count(text):
    found = search.find(search.read_query(text))
    return len(found.typed) + len(found.others)


def offers(text):
    """The searches to offer when *text* finds nothing: for each word no
    record has, the search with a word near it instead. One that would
    find nothing either is left out."""
    typed = letters.runs(text)
    runs = [run for run, _ in typed]
    unmet = {}
    for at, (run, words) in enumerate(typed[: search.MAX_QUERY_WORDS]):
        if _count(run):
            continue
        stems = search.hebrew_stems("".join(word for word, _ in words))
        keys = [
            place
            for place in map(sounds.place, [run, *stems])
            if not place.startswith(sounds.NO_KEY)
            and len(sounds.outline(place)) >= MIN_OUTLINE
        ]
        if keys:
            unmet[at] = keys
    if not unmet:
        return []

    by_outline = _keys_by_outline(
        {sounds.outline(key) for keys in unmet.values() for key in keys}
    )
    found = []
    for at, keys in unmet.items():
        for key in _nearest(keys, by_outline):
            written = _written(key)
            if written is None:
                continue
            query = " ".join([*runs[:at], written, *runs[at + 1 :]])
            count = _count(query)
            if count:
                found.append(Offer(query, count))
    return found[:MOST]
