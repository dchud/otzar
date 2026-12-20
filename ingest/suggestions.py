"""What the record form offers as a person types into one of its pickers.

Languages and roles come from the MARC lists and nowhere else, so for
those the suggestions are all there is to choose from. People,
publishers, subjects and shelves come from the catalog's own records:
offering what is already there is what keeps one person from being
entered under two spellings.

Matching is by the start of each word typed, in any order, with words
read as ``catalog.letters`` reads them, so that "halevi" finds ha-Leṿi.
"""

from functools import cache

from django.db.models import Count

from catalog.language_codes import language_name
from catalog.letters import spellings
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


def _forms(*names):
    """Every spelling of every one of *names*, and whether it is a name
    as written rather than closed up."""
    forms = {}
    for name in names:
        for position, spelling in enumerate(spellings(str(name))):
            forms[spelling] = forms.get(spelling, False) or position == 0
    return forms


def closeness(typed, forms):
    """How well one of the spellings *typed* matches any of *forms*.

    0 is the whole of one as written, 1 the start of one, 2 the start of
    words in them, and None no match.
    """
    if forms.get(typed[0]):
        return 0
    if any(form.startswith(spelling) for form in forms for spelling in typed):
        return 1
    words = " ".join(forms).split()
    if any(
        all(
            any(word.startswith(part) for word in words)
            for part in spelling.split()
        )
        for spelling in typed
    ):
        return 2
    return None


def _ranked(typed, rows):
    """The rows whose forms match, best first: (suggestion, closeness).

    A row is its suggestion, the forms it can be found under, and how
    many records have it. Among equal matches the most used comes first.
    """
    found = []
    for suggestion, forms, count in rows:
        near = closeness(typed, forms)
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
            _forms(
                code,
                language_name(code),
                name,
                *OTHER_LANGUAGE_NAMES.get(code, ()),
            ),
        )
        for code, name in MARC_LANGUAGES.items()
    ]


def _languages(typed):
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
            {
                form: whole
                for form, whole in forms.items()
                if form != language["value"] or form in typed
            },
            used.get(language["value"], 0),
        )
        for language, forms in _language_rows()
    ]
    if typed:
        return _ranked(typed, rows)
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
            _forms(*terms),
            len(order) - order.index(code) if code in COMMON_ROLES else 0,
        )
        for code, terms in words.items()
    ]


def _roles(typed):
    if typed:
        return _ranked(typed, _role_rows())
    rows = {role["value"]: role for role, _, _ in _role_rows()}
    return [(rows[code], 1) for code in COMMON_ROLES]


def _in_use(model):
    return model.objects.annotate(count=Count("records")).filter(count__gt=0)


def _people(typed):
    if not typed:
        return []
    return _ranked(
        typed,
        (
            (
                {
                    "value": author.pk,
                    "label": author.name,
                    "romanized": author.name_romanized,
                    "roles": [],
                    "detail": _records(author.count),
                },
                _forms(
                    author.name, author.name_romanized, *author.variant_names
                ),
                author.count,
            )
            for author in _in_use(Author)
        ),
    )


def _publishers(typed):
    if not typed:
        return []
    return _ranked(
        typed,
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
                _forms(publisher.name, publisher.name_romanized),
                publisher.count,
            )
            for publisher in _in_use(Publisher)
        ),
    )


def _subjects(typed):
    if not typed:
        return []
    return _ranked(
        typed,
        (
            (
                {
                    "value": subject.pk,
                    "label": subject.heading,
                    "detail": _records(subject.count),
                },
                _forms(subject.heading, subject.heading_romanized),
                subject.count,
            )
            for subject in _in_use(Subject)
        ),
    )


def _shelves(typed):
    rows = [
        (
            {
                "value": shelf.pk,
                "label": shelf.label,
                "detail": _records(shelf.count),
            },
            _forms(shelf.label),
            shelf.count,
        )
        for shelf in _in_use(Location)
    ]
    if typed:
        return _ranked(typed, rows)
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
    found = KINDS[kind](spellings(text))
    return {
        "results": [suggestion for suggestion, _ in found],
        "exact": any(near == 0 for _, near in found),
    }
