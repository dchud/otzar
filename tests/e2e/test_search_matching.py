"""End-to-end tests for how a search word matches, and in what order:
prefixes and Hebrew particles."""

from urllib.parse import urlencode

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import search_results


@pytest.fixture
def matching_records(db):
    """Records that tell a prefix hit, a whole-word hit and a particle
    apart, with unrelated filler so the ranking has something to weigh."""
    ensure_fts_table()

    guide = Record.objects.create(title="Guide for the Perplexed")
    guide.authors.add(
        Author.objects.create(name="רמב״ם", name_romanized="Rambam")
    )
    kuzari = Record.objects.create(title="ספר הכוזרי")
    exact = Record.objects.create(title="Torah commentary")
    longer = Record.objects.create(title="Torahs, Torahs and more Torahs")
    fillers = [
        Record.objects.create(title=f"Unrelated filler {i}") for i in range(6)
    ]

    for record in (guide, kuzari, exact, longer, *fillers):
        index_record(record)
    return {"guide": guide, "kuzari": kuzari, "exact": exact}


WRITTEN = "ספר זכרון לקהילת יאנובה ולעיירות הסביבה עם תמונות ומפות"
LONGER = "ספרות וספרים"
STRIPPED = "מספר"
HYPHENED = (
    "Sefer ha-Kuzari : the book of proof and argument, by Yehudah "
    "ha-Leṿi, translated with an introduction and notes"
)
LONGER_NAME = "Halevitz"


@pytest.fixture
def kinds_of_match(db):
    """Records that have ספר as written, a longer word that begins with
    it, and only מספר, which is ספר with a letter taken for a prefix;
    and one that writes Halevi with a hyphen, and Halevitz. The record
    with the better match has the long title, which bm25 marks down, so
    its place comes from the kind of match."""
    ensure_fts_table()
    for title in (
        STRIPPED,
        LONGER,
        WRITTEN,
        LONGER_NAME,
        HYPHENED,
        *(f"Unrelated filler {i}" for i in range(30)),
    ):
        index_record(Record.objects.create(title=title))


def search_url(live_server, query):
    return f"{live_server.url}/search/?{urlencode({'q': query})}"


@pytest.mark.django_db(transaction=True)
class TestSearchMatching:
    def test_a_partial_word_reaches_the_record(
        self, page, live_server, matching_records
    ):
        page.goto(search_url(live_server, "Ramb"))
        expect(
            search_results(page).get_by_text("Guide for the Perplexed")
        ).to_be_visible()

    def test_a_hebrew_base_word_reaches_the_prefixed_form(
        self, page, live_server, matching_records
    ):
        page.goto(live_server.url)
        box = page.locator("header").get_by_label("Search the catalog")
        box.fill("כוזרי")
        box.press("Enter")
        expect(search_results(page).get_by_text("ספר הכוזרי")).to_be_visible()

    def test_the_whole_word_is_listed_first(
        self, page, live_server, matching_records
    ):
        page.goto(search_url(live_server, "Torah"))
        expect(page.locator("text=2 results")).to_be_visible()
        expect(
            search_results(page).get_by_role("heading", level=2).first
        ).to_have_text("Torah commentary")

    def test_the_word_as_written_comes_before_a_stripped_one(
        self, page, live_server, kinds_of_match
    ):
        page.goto(search_url(live_server, "ספר"))
        expect(
            search_results(page).get_by_role("heading", level=2)
        ).to_have_text([WRITTEN, LONGER, STRIPPED])

    def test_a_word_written_with_a_hyphen_comes_before_a_longer_word(
        self, page, live_server, kinds_of_match
    ):
        page.goto(search_url(live_server, "halevi"))
        expect(
            search_results(page).get_by_role("heading", level=2)
        ).to_have_text([HYPHENED, LONGER_NAME])
