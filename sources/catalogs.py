"""The other libraries' catalogs, and how each is asked; and Open
Library, which is not a library's catalog.

One entry in ``CATALOGS`` holds everything that differs from one catalog
to the next. Code that needs to know which catalogs there are, or
anything about one of them, reads it from here, so a catalog that answers
SRU with MARC is added by adding its entry.

``SOURCES`` adds ``OPEN_LIBRARY`` to them: everywhere a record can come
from, with the names a record's page gives each. How Open Library is
asked is in ``sources.openlibrary``.

An entry is plain data. ``in_use()`` is the one place that says which of
the catalogs are asked.
"""

from dataclasses import dataclass
from typing import ClassVar

# The steps of a title search: the name of each, and its CQL template.
#
# A template has placeholders: {title}, {title_romanized}, {publisher},
# {place}, {date}. A step is skipped when the book has nothing for one of
# them. Each is filled with a quoted CQL string, so a template adds no quotes.
# How a publisher and a date are filled is in ``sources.cascade``.
#
# A date comes last in its template: the National Library of Israel refuses a
# query with two years in it that goes on after them.
Steps = tuple[tuple[str, str], ...]


@dataclass(frozen=True, kw_only=True)
class Source:
    """Somewhere a record can come from."""

    # Whether it is a library's catalog.
    library_catalog: ClassVar[bool] = False

    # What is stored with a record that came from it. It never changes.
    code: str
    # Its name: "National Library of Israel", "Open Library".
    name: str
    # As a label names it, where there is room for a word: "DNB number".
    short: str
    # The word a sentence puts before its name, if any.
    article: str = "the"
    # Whether the number it files a record under is kept as a number of its
    # own. The Library of Congress's is the LCCN, which other catalogs give
    # as well.
    keeps_own_number: bool = True

    @property
    def in_a_sentence(self) -> str:
        """Its name as a sentence gives it: "the National Library of
        Israel", "Open Library"."""
        return f"{self.article} {self.name}".strip()


@dataclass(frozen=True, kw_only=True)
class Catalog(Source):
    """A library's catalog that answers SRU with MARC records."""

    library_catalog: ClassVar[bool] = True

    # The address of its SRU server. ``SRU_<code>_URL`` in the environment
    # stands in for it.
    url: str
    # The CQL index that takes an ISBN.
    isbn_index: str
    version: str = "1.1"
    # What it calls MARC 21 in XML.
    schema: str = "marcxml"
    # Whether it is asked for an ISBN only when the others have nothing.
    last_resort: bool = False
    # How it is searched from a title page, the narrowest search first. With
    # none, it is not searched for a title at all.
    title_steps: Steps = ()
    # How it is searched for the set that a volume is part of. Each step is
    # taken only when the one before gave part of what it found.
    set_steps: Steps = ()
    # Whether it reads nothing but plain Latin letters.
    latin_only: bool = False


CATALOGS = (
    Catalog(
        code="NLI",
        name="National Library of Israel",
        short="NLI",
        url="https://nli.alma.exlibrisgroup.com/view/sru/972NNL_INST",
        version="1.2",
        isbn_index="alma.isbn",
        # The publisher comes before the place, because most Hebrew books are
        # from one of a few cities.
        title_steps=(
            (
                "title+publisher+date",
                (
                    "alma.title={title} AND alma.publisher all {publisher}"
                    " AND alma.main_pub_date={date}"
                ),
            ),
            (
                "title+place+date",
                (
                    "alma.title={title} AND alma.publisher_location={place}"
                    " AND alma.main_pub_date={date}"
                ),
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
            ("title", "alma.title={title}"),
        ),
        # Without the year first: a set is filed under the year of its first
        # volume, and the one in hand can be a later one.
        set_steps=(
            (
                "set+publisher",
                "alma.title={title} AND alma.publisher all {publisher}",
            ),
            (
                "set+publisher+date",
                (
                    "alma.title={title} AND alma.publisher all {publisher}"
                    " AND alma.main_pub_date={date}"
                ),
            ),
        ),
    ),
    Catalog(
        code="LC",
        name="Library of Congress",
        short="LC",
        url="http://lx2.loc.gov:210/LCDB",
        isbn_index="bath.isbn",
        keeps_own_number=False,
        title_steps=(
            (
                "romanized_title+date",
                "dc.title={title_romanized} AND dc.date={date}",
            ),
            ("title+date", "dc.title={title} AND dc.date={date}"),
            ("romanized_title", "dc.title={title_romanized}"),
            ("title", "dc.title={title}"),
        ),
        latin_only=True,
    ),
    Catalog(
        code="DNB",
        name="Deutsche Nationalbibliothek",
        short="DNB",
        url="https://services.dnb.de/sru/dnb",
        isbn_index="dnb.num",
        schema="MARC21-xml",
    ),
    Catalog(
        code="K10PLUS",
        name="K10plus union catalog",
        short="K10plus",
        url="https://sru.k10plus.de/opac-de-627",
        isbn_index="pica.isb",
        last_resort=True,
    ),
    Catalog(
        code="PENN",
        name="University of Pennsylvania Libraries",
        short="Penn",
        url="https://upenn.alma.exlibrisgroup.com/view/sru/01UPENN_INST",
        version="1.2",
        isbn_index="alma.isbn",
        last_resort=True,
    ),
    Catalog(
        code="UMN",
        name="University of Minnesota Libraries",
        short="Minnesota",
        url="https://umn.alma.exlibrisgroup.com/view/sru/01UMN_INST",
        version="1.2",
        isbn_index="alma.isbn",
        last_resort=True,
    ),
)

# Open Library, which gives its editions in JSON of its own, made from
# library catalogs' records or from booksellers' data. It is asked for an
# ISBN only when no catalog has a record for it. Its number for an edition
# is the edition's key: "OL22378020M".
OPEN_LIBRARY = Source(
    code="OPENLIB", name="Open Library", short="Open Library", article=""
)

# Everywhere a record can come from.
SOURCES = (*CATALOGS, OPEN_LIBRARY)

# The sources whose own number for a record is kept, by the type of number
# it is, which is the source's code.
OWN_NUMBERS = {s.code: s for s in SOURCES if s.keeps_own_number}

_BY_CODE = {s.code: s for s in SOURCES}


def by_code(code: str | None) -> Source | None:
    """The source with *code*, or None."""
    return _BY_CODE.get(code or "")


def named(code: str | None) -> str:
    """The source with *code* as a sentence names it: "the Library of
    Congress". A code that is no source's stands for itself."""
    source = by_code(code)
    return source.in_a_sentence if source else code or ""


def in_use() -> tuple[Catalog, ...]:
    """The catalogs that are asked, in the order they are listed."""
    return CATALOGS


def searched_by_title() -> tuple[Catalog, ...]:
    """The catalogs that are asked about a title page."""
    return tuple(catalog for catalog in in_use() if catalog.title_steps)
