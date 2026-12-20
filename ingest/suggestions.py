"""What the record form offers as a person types into one of its pickers.

Languages and roles come from the MARC lists and nowhere else, so for
those the suggestions are all there is to choose from. People,
publishers, subjects and shelves come from the catalog's own records:
offering what is already there is what keeps one person from being
entered under two spellings.

Matching is by the start of each word typed, in any order, ignoring
case, accents, vowel points and the apostrophes of romanization, so that
"halevi" finds ha-Leṿi.
"""

import re
import unicodedata
from functools import cache

from django.db.models import Count

from catalog.language_codes import language_name
from catalog.marc_languages import MARC_LANGUAGES
from catalog.models import Author, Location, Publisher, Record, Subject
from catalog.relators import (
    CHOICES,
    COMMON_ROLES,
    EVERYDAY_WORDS,
    OTHER_TERMS,
)

LIMIT = 8
# How many to offer before anything is typed. A home has few enough
# shelves to list.
SHELVES_AT_FIRST = 30

# Names people use for a language that neither MARC nor ISO gives it.
OTHER_LANGUAGE_NAMES = {
    "dut": ("Flemish",),
    "heb": ("עברית", "Ivrit"),
    "jrb": ("Yahudic",),
    "lad": ("Judeo-Spanish", "Judezmo", "Spaniolit"),
    "per": ("Farsi",),
    "spa": ("Castilian",),
    "yid": ("ייִדיש",),
}

_INSIDE_WORD_RE = re.compile(r"[ʻʼ'’‘`\"״׳“”]")
_BETWEEN_WORDS_RE = re.compile(r"[\W_]+")


def fold(text):
    """The letters of *text* alone, for comparing what was typed."""
    text = unicodedata.normalize("NFKD", text or "").casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return _BETWEEN_WORDS_RE.sub(" ", _INSIDE_WORD_RE.sub("", text)).strip()


def closeness(query, forms):
    """How well folded *query* matches any of the folded *forms*.

    0 is the whole of one, 1 the start of one, 2 the start of words in
    them, and None no match.
    """
    if query in forms:
        return 0
    if any(form.startswith(query) for form in forms):
        return 1
    words = " ".join(forms).split()
    if all(
        any(word.startswith(part) for word in words) for part in query.split()
    ):
        return 2
    return None


def _ranked(query, rows):
    """The rows whose forms match, best first: (suggestion, closeness).

    A row is its suggestion, the forms it can be found under, and how
    many records have it. Among equal matches the most used comes first.
    """
    found = []
    for suggestion, forms, count in rows:
        near = closeness(query, forms)
        if near is not None:
            found.append((near, -count, suggestion["label"], suggestion))
    found.sort(key=lambda row: row[:3])
    return [(row[3], row[0]) for row in found[:LIMIT]]


def _records(count):
    return f"{count} record{'' if count == 1 else 's'}"


@cache
def _language_rows():
    return [
        (
            {"value": code, "label": language_name(code), "detail": ""},
            {
                code,
                *map(
                    fold,
                    (
                        language_name(code),
                        name,
                        *OTHER_LANGUAGE_NAMES.get(code, ()),
                    ),
                ),
            },
        )
        for code, name in MARC_LANGUAGES.items()
    ]


def _languages(query):
    used = dict(
        Record.objects.filter(language__in=MARC_LANGUAGES)
        .values_list("language")
        .annotate(Count("pk"))
        .order_by()
    )
    rows = [
        (
            language,
            # A code is found by the whole of it, not by its start.
            forms if query in forms else forms - {language["value"]},
            used.get(language["value"], 0),
        )
        for language, forms in _language_rows()
    ]
    if query:
        return _ranked(query, rows)
    rows = sorted(
        (row for row in rows if row[2]),
        key=lambda row: (-row[2], row[0]["label"]),
    )
    return [(language, 1) for language, _, _ in rows[:LIMIT]]


@cache
def _role_rows():
    words = {code: [name] for code, name in CHOICES.items()}
    for term, code in OTHER_TERMS.items():
        if code in words:
            words[code].append(term)
    for code, terms in EVERYDAY_WORDS.items():
        words[code].extend(terms)
    order = list(COMMON_ROLES)
    return [
        (
            {
                "value": code,
                "label": CHOICES[code],
                "detail": COMMON_ROLES.get(code, ""),
            },
            set(map(fold, terms)),
            len(order) - order.index(code) if code in COMMON_ROLES else 0,
        )
        for code, terms in words.items()
    ]


def _roles(query):
    if query:
        return _ranked(query, _role_rows())
    rows = {role["value"]: role for role, _, _ in _role_rows()}
    return [(rows[code], 1) for code in COMMON_ROLES]


def _in_use(model):
    return model.objects.annotate(count=Count("records")).filter(count__gt=0)


def _people(query):
    if not query:
        return []
    return _ranked(
        query,
        (
            (
                {
                    "value": author.pk,
                    "label": author.name,
                    "romanized": author.name_romanized,
                    "roles": [],
                    "detail": _records(author.count),
                },
                {
                    fold(str(form))
                    for form in (
                        author.name,
                        author.name_romanized,
                        *author.variant_names,
                    )
                    if form
                },
                author.count,
            )
            for author in _in_use(Author)
        ),
    )


def _publishers(query):
    if not query:
        return []
    return _ranked(
        query,
        (
            (
                {
                    "value": publisher.pk,
                    "label": publisher.name,
                    "detail": " · ".join(
                        filter(
                            None, (publisher.place, _records(publisher.count))
                        )
                    ),
                },
                {
                    fold(form)
                    for form in (publisher.name, publisher.name_romanized)
                    if form
                },
                publisher.count,
            )
            for publisher in _in_use(Publisher)
        ),
    )


def _subjects(query):
    if not query:
        return []
    return _ranked(
        query,
        (
            (
                {
                    "value": subject.pk,
                    "label": subject.heading,
                    "detail": _records(subject.count),
                },
                {
                    fold(form)
                    for form in (subject.heading, subject.heading_romanized)
                    if form
                },
                subject.count,
            )
            for subject in _in_use(Subject)
        ),
    )


def _shelves(query):
    rows = [
        (
            {
                "value": shelf.pk,
                "label": shelf.label,
                "detail": _records(shelf.count),
            },
            {fold(shelf.label)},
            shelf.count,
        )
        for shelf in _in_use(Location)
    ]
    if query:
        return _ranked(query, rows)
    return [(shelf, 1) for shelf, _, _ in rows[:SHELVES_AT_FIRST]]


KINDS = {
    "language": _languages,
    "role": _roles,
    "person": _people,
    "publisher": _publishers,
    "subject": _subjects,
    "shelf": _shelves,
}


def suggest(kind, text):
    """What to offer for *text*, and whether one of them is just that."""
    found = KINDS[kind](fold(text))
    return {
        "results": [suggestion for suggestion, _ in found],
        "exact": any(near == 0 for _, near in found),
    }
