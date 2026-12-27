"""End-to-end tests for searching by a word's other spellings, and for
the list of them in the admin."""

import re

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record, SpellingGroup
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import login, search_results

PHONE = {"width": 390, "height": 844}


@pytest.fixture
def names(db):
    """Thirty records that write Chaim and three that write it another
    way, which are the newest."""
    ensure_fts_table()
    for number in range(30):
        record = Record.objects.create(
            title=f"Chaim, part {number}",
            language="yid",
            date_of_publication=1900 + number,
        )
        index_record(record)
    for title, name, language in (
        ("Essays", "Grade, Ḥayim", "heb"),
        ("Poems", "Guri, Ḥayim", "heb"),
        ("Sketches", "Ben-Haim, Paul", "eng"),
    ):
        record = Record.objects.create(
            title=title, language=language, date_of_publication=2000
        )
        record.authors.add(Author.objects.create(name=name))
        index_record(record)


@pytest.fixture
def shabbat(db):
    """A group of spellings, and a record that has one of them."""
    ensure_fts_table()
    index_record(Record.objects.create(title="Hilkhot Shabbos"))
    return SpellingGroup.objects.create(spellings="Shabbat\nShabbos")


def other_spellings(page):
    """The records found by another spelling, as a list named by the line
    over it."""
    return page.get_by_role("main").get_by_role(
        "list", name=re.compile("^Other spellings:")
    )


def search(page, words):
    box = page.locator("header").get_by_label("Search the catalog")
    box.fill(words)
    box.press("Enter")


@pytest.mark.django_db(transaction=True)
class TestTheTwoGroups:
    def test_the_typed_word_comes_first_and_the_heading_leads_to_the_rest(
        self, page, live_server, names
    ):
        page.goto(live_server.url)
        search(page, "Chaim")
        expect(
            page.get_by_role(
                "heading",
                name="30 results for “Chaim”, and 3 with other spellings",
            )
        ).to_be_visible()
        expect(search_results(page).get_by_role("listitem")).to_have_count(25)
        expect(other_spellings(page)).to_have_count(0)

        page.get_by_role("link", name="3 with other spellings").click()
        expect(
            page.get_by_role("heading", name="Other spellings: Ḥayim, Haim")
        ).to_be_in_viewport()
        expect(search_results(page).get_by_role("listitem")).to_have_count(5)
        expect(other_spellings(page).get_by_role("listitem")).to_have_count(3)

    def test_sorting_by_year_keeps_the_typed_word_first(
        self, page, live_server, names
    ):
        page.goto(f"{live_server.url}/search/?q=Chaim")
        page.get_by_label("Sort").select_option("Year, newest first")
        page.wait_for_url("**sort=year**")
        expect(
            search_results(page).get_by_role("heading", level=2).first
        ).to_have_text("Chaim, part 29")

    def test_the_filters_on_a_phone_cover_both(self, page, live_server, names):
        page.set_viewport_size(PHONE)
        page.goto(f"{live_server.url}/search/?q=Chaim")
        page.get_by_role("link", name="Filters", exact=True).click()
        sheet = page.get_by_role("complementary", name="Filters")
        expect(sheet.get_by_role("link", name="Yiddish")).to_contain_text("30")
        sheet.get_by_role("link", name="Hebrew").click()

        expect(
            page.get_by_role(
                "heading",
                name="0 results for “Chaim”, and 2 with other spellings",
            )
        ).to_be_visible()
        expect(
            page.get_by_role("heading", name="Other spellings: Ḥayim")
        ).to_be_visible()
        expect(other_spellings(page).get_by_role("listitem")).to_have_count(2)

    def test_next_goes_from_one_group_into_the_other(
        self, page, live_server, names
    ):
        page.goto(f"{live_server.url}/search/?q=Chaim&sort=year-asc&page=2")
        page.set_viewport_size(PHONE)
        search_results(page).get_by_role("link").last.click()
        expect(
            page.get_by_role("heading", name="Chaim, part 29")
        ).to_be_visible()
        page.get_by_role("link", name="Next").click()
        expect(
            page.get_by_role("heading", name="Sketches", level=1)
        ).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestNothingFound:
    def test_the_nearest_word_is_a_search(self, page, live_server, db):
        ensure_fts_table()
        index_record(Record.objects.create(title="The Jews of Bialystok"))
        page.goto(live_server.url)
        search(page, "Bialistok")
        expect(
            page.get_by_role("heading", name="Nothing has “Bialistok”")
        ).to_be_visible()
        page.get_by_role("link", name="Bialystok").click()
        expect(
            search_results(page).get_by_text("The Jews of Bialystok")
        ).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestACharacterReadAsTwoWords:
    """½ is read as two words, 1 and 2. The words after it are still
    named as the record writes them."""

    def test_the_line_names_the_spelling_found(self, page, live_server, db):
        ensure_fts_table()
        index_record(Record.objects.create(title="2½ Shabbos lider"))
        SpellingGroup.objects.create(spellings="Shabbat\nShabbos")
        page.goto(live_server.url)
        search(page, "shabbat")
        expect(
            page.get_by_role(
                "heading", name="Other spellings: Shabbos", exact=True
            )
        ).to_be_visible()
        expect(
            other_spellings(page).get_by_text("2½ Shabbos lider")
        ).to_be_visible()

    def test_the_nearest_word_is_offered(self, page, live_server, db):
        ensure_fts_table()
        index_record(Record.objects.create(title="2½ Zemirot"))
        page.goto(live_server.url)
        search(page, "zemirat")
        expect(
            page.get_by_role("heading", name="Nothing has “zemirat”")
        ).to_be_visible()
        page.get_by_role("link", name="Zemirot", exact=True).click()
        expect(search_results(page).get_by_text("2½ Zemirot")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestTheListInTheAdmin:
    @pytest.fixture(autouse=True)
    def owner(self, page, live_server, django_user_model):
        django_user_model.objects.create_superuser(
            "testadmin", password="testpass123"
        )
        login(page, live_server)

    def _open_list(self, page, live_server):
        page.goto(f"{live_server.url}/admin/")
        page.get_by_role("link", name="Other spellings").first.click()

    def test_a_group_is_turned_off_in_the_list(
        self, page, live_server, shabbat
    ):
        page.goto(f"{live_server.url}/search/?q=Shabbat")
        expect(
            other_spellings(page).get_by_text("Hilkhot Shabbos")
        ).to_be_visible()

        self._open_list(page, live_server)
        page.get_by_role("checkbox", name="On: Shabbat, Shabbos").uncheck()
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_text("changed successfully")).to_be_visible()

        page.goto(f"{live_server.url}/search/?q=Shabbat")
        expect(page.get_by_text("No records match")).to_be_visible()

    def test_a_group_is_added(self, page, live_server, shabbat):
        index_record(Record.objects.create(title="Khanike-lider"))
        self._open_list(page, live_server)
        page.get_by_role("link", name="Add group of spellings").click()
        expect(
            page.get_by_text("A search for any of these finds all of them.")
        ).to_be_visible()

        spellings = page.get_by_label("Spellings")
        spellings.fill("Hanukkah")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_text("Give two spellings or more")).to_be_visible()

        spellings.fill("Hanukkah\nKhanike\n\nChanukah")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(
            page.get_by_text("“Chanukah” adds nothing: the search already")
        ).to_be_visible()

        page.goto(f"{live_server.url}/search/?q=Hanukkah")
        expect(
            other_spellings(page).get_by_text("Khanike-lider")
        ).to_be_visible()
