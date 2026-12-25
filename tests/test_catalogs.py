"""The table of catalogs, which the search, the models and the pages read."""

import re

import pytest

from catalog.models import ExternalIdentifier, OtherSource, Record
from sources.catalogs import (
    CATALOGS,
    OWN_NUMBERS,
    SOURCES,
    named,
    searched_by_title,
)

STEPS = [
    pytest.param(template, id=f"{catalog.code} {name}")
    for catalog in CATALOGS
    for name, template in (*catalog.title_steps, *catalog.set_steps)
]


def test_a_code_stands_for_one_source_and_fits_where_it_is_stored():
    codes = [source.code for source in SOURCES]
    assert len(set(codes)) == len(codes)
    for model, name in (
        (Record, "source_catalog"),
        (OtherSource, "catalog"),
        (ExternalIdentifier, "identifier_type"),
    ):
        assert max(map(len, codes)) <= model._meta.get_field(name).max_length


def test_a_record_can_come_from_any_of_them_or_open_library():
    choices = dict(Record._meta.get_field("source_catalog").choices)
    assert choices.items() >= {c.code: c.name for c in CATALOGS}.items()
    assert choices["OPENLIB"] == "Open Library"


def test_a_sentence_names_a_catalog_with_the_and_open_library_without():
    assert named("LC") == "the Library of Congress"
    assert named("OPENLIB") == "Open Library"
    assert named("") == ""


@pytest.mark.parametrize("template", STEPS)
def test_a_step_asks_only_for_what_a_title_page_gives(template):
    assert set(re.findall(r"{(\w+)}", template)) <= {
        "title",
        "title_romanized",
        "publisher",
        "place",
        "date",
    }


@pytest.mark.parametrize("template", STEPS)
def test_a_date_comes_last(template):
    """The National Library of Israel refuses a query that goes on after
    two years."""
    assert "{date}" not in template.removesuffix("{date}")


def test_a_title_page_is_looked_for_where_there_are_steps_for_it():
    assert [c.code for c in searched_by_title()] == ["NLI", "LC"]


def test_every_number_a_catalog_files_under_is_kept_but_the_lccn():
    """The Library of Congress files under the LCCN, which is a type of
    its own. Open Library's number for an edition is kept too."""
    assert "LC" not in OWN_NUMBERS
    assert "OPENLIB" in OWN_NUMBERS
    types = dict(ExternalIdentifier._meta.get_field("identifier_type").choices)
    assert set(OWN_NUMBERS) <= set(types)
