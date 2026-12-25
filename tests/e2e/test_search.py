"""End-to-end tests for the catalog: search, and the frame it is shown
in -- the filters, the results and the preview of one record."""

import re

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record, Series, Subject
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import search_results

DESK = {"width": 1280, "height": 900}
TABLET = {"width": 900, "height": 900}
PHONE = {"width": 390, "height": 844}

TITLE = "The social life of information"
GERMAN = "Der Zauberberg"
LONG_TITLE = (
    "Hidushe ha-Ramban : Masekhet Yevamot : le-rabenu Mosheh bar Nahman "
    "al-pi kitve-yad be-tseruf mavo, tsiyune mekorot, mekabilot, he'arot "
    "u-be'urim"
)
LONG_SUBJECT = (
    "Jewish women -- Religious life -- History -- Talmudic period, "
    "10-425 -- Sources"
)

# Nothing in the element is clipped: no ellipsis on one line, and no
# lines cut off below.
NOTHING_CUT_OFF = """el => el.scrollWidth <= el.clientWidth
    && el.scrollHeight <= el.clientHeight"""


def header_search(page):
    return page.locator("header").get_by_role(
        "searchbox", name="Search the catalog"
    )


def filters(page):
    return page.get_by_role("complementary", name="Filters")


def preview(page):
    return page.get_by_role("complementary", name="Preview")


@pytest.mark.django_db(transaction=True)
class TestCatalogSearch:
    def test_nothing_typed_lists_the_whole_catalog(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/search/")
        expect(page.get_by_role("heading", level=1)).to_have_text("Catalog")
        expect(search_results(page).get_by_text(TITLE)).to_be_visible()

    def test_search_from_home(self, page, live_server, sample_record):
        page.goto(live_server.url)
        header_search(page).fill("social life")
        header_search(page).press("Enter")
        expect(search_results(page).get_by_text(TITLE)).to_be_visible()
        expect(header_search(page)).to_have_value("social life")

    def test_search_by_author(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/search/?q=Brown")
        expect(search_results(page).get_by_text(TITLE)).to_be_visible()

    def test_search_by_isbn(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/search/?q=0875847625")
        expect(search_results(page).get_by_text(TITLE)).to_be_visible()

    def test_search_no_results(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/search/?q=xyznonexistent")
        expect(page.get_by_text("No records match")).to_be_visible()

    def test_search_with_punctuation(self, page, live_server, sample_record):
        """Commas and other punctuation should not cause errors."""
        page.goto(
            f"{live_server.url}/search/?q=Harvard+Business+School+Press,"
        )
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "for “Harvard Business School Press,”"
        )


@pytest.mark.django_db(transaction=True)
class TestHoweverItIsTyped:
    """A book is found by what a person would type on their keyboard."""

    @pytest.fixture
    def book(self):
        ensure_fts_table()
        record = Record.objects.create(
            title="בְּרֵאשִׁית רַבָּה", title_romanized="Toldot Erets-Yiśraʼel"
        )
        record.authors.add(Author.objects.create(name="Yehudah ha-Leṿi"))
        record.series.add(Series.objects.create(title="ArtScroll series"))
        record.external_identifiers.create(
            identifier_type="ISBN", value="9780827609426"
        )
        index_record(record)

    @pytest.mark.parametrize(
        "typed",
        [
            "erets yisrael",
            "toldot erets-yisra'el",
            "halevi",
            "בראשית רבה",
            "artscroll series",
            "978-0-8276-0942-6",
            "978 0 8276 0942 6",
            "0827609426",
        ],
    )
    def test_the_book_is_found(self, page, live_server, book, typed):
        page.goto(live_server.url)
        header_search(page).fill(typed)
        header_search(page).press("Enter")
        expect(page.get_by_role("heading", level=1)).to_contain_text(
            "1 result"
        )
        expect(
            search_results(page).get_by_text("Toldot Erets-Yiśraʼel")
        ).to_be_visible()

    def test_a_search_with_no_letters_in_it_finds_nothing(
        self, page, live_server, book
    ):
        for typed in ("%00", "%22", "--"):
            response = page.goto(f"{live_server.url}/search/?q={typed}")
            assert response.status == 200
            expect(page.get_by_text("No records match")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestFrontPage:
    def test_the_front_page_leads_with_the_totals(
        self, page, live_server, sample_record, german_record
    ):
        page.goto(live_server.url)
        expect(
            page.get_by_text("2 records · 2 authors · 2 languages")
        ).to_be_visible()

    def test_the_front_page_lists_the_browse_lists(
        self, page, live_server, sample_record
    ):
        page.goto(live_server.url)
        lists = page.get_by_role("navigation", name="Browse lists")
        expect(lists.get_by_role("link", name="Authors 2")).to_be_visible()
        lists.get_by_role("link", name="Subjects").click()
        expect(page).to_have_url(f"{live_server.url}/browse/subjects/")

    def test_a_search_replaces_the_totals_with_its_count(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/?q=social")
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "1 result for “social”"
        )
        expect(
            page.get_by_role("navigation", name="Browse lists")
        ).to_have_count(0)


@pytest.mark.django_db(transaction=True)
class TestFilters:
    def test_a_filter_narrows_the_results_and_can_be_removed(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)

        filters(page).get_by_role("link", name=re.compile("^German")).click()

        expect(search_results(page).get_by_text(GERMAN)).to_be_visible()
        expect(search_results(page).get_by_text(TITLE)).to_have_count(0)

        page.get_by_role(
            "link", name=re.compile("Remove filter: Language, German")
        ).click()
        expect(search_results(page).get_by_text(TITLE)).to_be_visible()
        expect(search_results(page).get_by_text(GERMAN)).to_be_visible()

    def test_a_chosen_value_says_so(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(DESK)
        page.goto(f"{live_server.url}/?language=ger")

        chosen = filters(page).get_by_role("link", name=re.compile("^German"))
        expect(chosen).to_have_attribute("aria-current", "true")
        expect(chosen).to_contain_text("chosen; remove")

    def test_each_value_draws_its_count_as_a_bar(
        self, page, live_server, sample_record, german_record
    ):
        """English and German hold one record each, so their bars are
        the same length."""
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        language = filters(page).get_by_role("region", name="Language")
        english = language.get_by_role("link", name=re.compile("^English"))
        german = language.get_by_role("link", name=re.compile("^German"))

        def bar_width(link):
            return link.evaluate(
                "el => el.querySelector('[aria-hidden=\"true\"]:last-child')"
                ".getBoundingClientRect().width"
            )

        assert bar_width(english) > 0
        assert bar_width(english) == bar_width(german)

    def test_a_bar_is_as_long_as_its_share_of_the_largest(
        self, page, live_server, sample_record, german_record
    ):
        """Two English records to one German: the German bar is half the
        English one, which spans the column."""
        index_record(Record.objects.create(title="Second", language="eng"))
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        language = filters(page).get_by_role("region", name="Language")

        def bar_width(name):
            link = language.get_by_role("link", name=re.compile(f"^{name}"))
            return link.evaluate(
                "el => el.querySelector('[aria-hidden=\"true\"]:last-child')"
                ".getBoundingClientRect().width"
            )

        english = bar_width("English")
        assert english > 0
        assert abs(english - 2 * bar_width("German")) <= 1

    @pytest.mark.parametrize("viewport", [DESK, PHONE], ids=["desk", "phone"])
    def test_a_long_value_is_shown_in_full_beside_its_count(
        self, page, live_server, sample_record, viewport
    ):
        heading = LONG_SUBJECT
        sample_record.subjects.add(Subject.objects.create(heading=heading))
        page.set_viewport_size(viewport)
        page.goto(f"{live_server.url}/#filters")

        subject = filters(page).get_by_role("region", name="Subject")
        value = subject.get_by_text(heading, exact=True)
        count = subject.get_by_role(
            "link", name=re.compile(re.escape(heading))
        ).get_by_text("1", exact=True)
        expect(value).to_be_visible()
        assert value.evaluate(NOTHING_CUT_OFF)
        assert value.bounding_box()["y"] == count.bounding_box()["y"]

    def test_on_a_phone_filters_open_as_a_sheet(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(PHONE)
        page.goto(live_server.url)
        expect(filters(page)).to_be_hidden()

        page.get_by_role("link", name="Filters", exact=True).click()
        expect(filters(page)).to_be_visible()
        expect(
            filters(page).get_by_role("heading", name="Filters")
        ).to_be_visible()

        filters(page).get_by_role("link", name=re.compile("^German")).click()
        expect(filters(page)).to_be_hidden()
        expect(search_results(page).get_by_text(GERMAN)).to_be_visible()
        expect(search_results(page).get_by_text(TITLE)).to_have_count(0)

    def test_the_sheet_closes_without_choosing(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(PHONE)
        page.goto(f"{live_server.url}/#filters")
        expect(filters(page)).to_be_visible()

        page.get_by_role("link", name="Close filters").click()
        expect(filters(page)).to_be_hidden()


@pytest.mark.django_db(transaction=True)
class TestResults:
    def test_a_row_shows_year_language_and_shelf(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        row = search_results(page).get_by_role("link", name=re.compile(TITLE))
        expect(row).to_contain_text("2000")
        expect(row).to_contain_text("English")
        expect(row).to_contain_text("Floor 1, Shelf A")
        expect(row).to_contain_text("Brown, John Seely; Duguid, Paul")

    @pytest.mark.parametrize("viewport", [DESK, PHONE], ids=["desk", "phone"])
    def test_a_long_title_and_byline_are_shown_in_full(
        self, page, live_server, db, viewport
    ):
        ensure_fts_table()
        author = Author.objects.create(name="Ramban; Chavel, Charles B.")
        record = Record.objects.create(title=LONG_TITLE)
        record.authors.add(author)
        index_record(record)
        page.set_viewport_size(viewport)
        page.goto(live_server.url)

        row = search_results(page).get_by_role("listitem").first
        for part in (
            row.get_by_role("heading", name=LONG_TITLE),
            row.get_by_text("Ramban; Chavel, Charles B."),
        ):
            expect(part).to_be_visible()
            assert part.evaluate(NOTHING_CUT_OFF), part

    def test_year_language_and_shelf_line_up_from_row_to_row(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        rows = search_results(page)
        social = rows.get_by_role("link", name=re.compile(TITLE))
        german = rows.get_by_role("link", name=re.compile(GERMAN))
        expect(social).to_contain_text("Floor 1, Shelf A")
        expect(german).not_to_contain_text("Shelf")

        years = [
            row.get_by_text(year, exact=True).bounding_box()
            for row, year in ((social, "2000"), (german, "1924"))
        ]
        titles = [
            row.get_by_role("heading", level=2).bounding_box()
            for row in (social, german)
        ]
        assert years[0]["x"] == years[1]["x"]
        assert titles[0]["width"] == titles[1]["width"]

    def test_sorting_by_year(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)

        page.get_by_label("Sort").select_option("Year, oldest first")

        expect(page).to_have_url(re.compile(r"sort=year-asc"))
        expect(
            search_results(page).get_by_role("heading", level=2).first
        ).to_have_text(GERMAN)

    @pytest.mark.parametrize("viewport", [DESK, PHONE], ids=["desk", "phone"])
    def test_the_romanized_title_is_under_a_title_in_another_script(
        self, page, live_server, db, viewport
    ):
        ensure_fts_table()
        record = Record.objects.create(
            title="ספר הכוזרי", title_romanized="Sefer ha-Kuzari"
        )
        index_record(record)
        page.set_viewport_size(viewport)
        page.goto(f"{live_server.url}/?q=kuzari")

        row = search_results(page).get_by_role("listitem")
        title = row.get_by_role("heading", name="ספר הכוזרי")
        romanized = row.get_by_text("Sefer ha-Kuzari", exact=True)
        expect(title).to_be_visible()
        expect(romanized).to_be_visible()
        below = title.bounding_box()["y"] + title.bounding_box()["height"]
        assert romanized.bounding_box()["y"] >= below

    def test_a_romanized_title_the_same_as_the_title_is_not_repeated(
        self, page, live_server, db
    ):
        ensure_fts_table()
        record = Record.objects.create(
            title="The Kuzari", title_romanized="The Kuzari"
        )
        index_record(record)
        page.set_viewport_size(DESK)
        page.goto(live_server.url)

        expect(
            search_results(page).get_by_text("The Kuzari", exact=True)
        ).to_have_count(1)

    def test_results_run_on_to_further_pages(self, page, live_server, db):
        ensure_fts_table()
        for number in range(30):
            index_record(Record.objects.create(title=f"Volume {number}"))
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        expect(page.get_by_text("1–25 of 30")).to_be_visible()

        page.get_by_role("link", name="Next page").click()
        expect(page.get_by_text("26–30 of 30")).to_be_visible()
        expect(search_results(page).get_by_role("listitem")).to_have_count(5)


@pytest.mark.django_db(transaction=True)
class TestPreview:
    def test_the_first_result_is_previewed(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(DESK)
        page.goto(f"{live_server.url}/?q=social")
        expect(
            preview(page).get_by_role("heading", name=TITLE)
        ).to_be_visible()
        expect(preview(page)).to_contain_text("Record from")
        expect(preview(page)).to_contain_text("Library of Congress")

    def test_picking_a_result_previews_it_in_place(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)

        row = search_results(page).get_by_role("link", name=re.compile(TITLE))
        row.click()

        expect(
            preview(page).get_by_role("heading", name=TITLE)
        ).to_be_visible()
        expect(row).to_have_attribute("aria-current", "true")
        expect(page).to_have_url(
            f"{live_server.url}/?selected={sample_record.record_id}"
        )

    def test_the_preview_opens_the_record(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(DESK)
        page.goto(f"{live_server.url}/?q=social")
        preview(page).get_by_role("link", name="Open record").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(TITLE)

    def test_picking_a_result_with_the_keyboard_goes_to_the_preview(
        self, page, live_server, sample_record, german_record
    ):
        """The heading is read out, what follows it is one Tab away, and
        Escape goes back to the row."""
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        row = search_results(page).get_by_role("link", name=re.compile(TITLE))
        row.press("Enter")

        expect(
            preview(page).get_by_role("heading", name=TITLE)
        ).to_be_focused()
        page.keyboard.press("Escape")
        expect(row).to_be_focused()

        # The one already shown can be gone to as well.
        row.press("Enter")
        opens = preview(page).get_by_role("link", name="Open record")
        heading = preview(page).get_by_role("heading", name=TITLE)
        expect(heading).to_be_focused()
        for _ in range(10):
            page.keyboard.press("Tab")
            if opens.evaluate("el => el === document.activeElement"):
                break
        expect(opens).to_be_focused()

    def test_picking_a_result_with_the_mouse_leaves_the_focus(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(DESK)
        page.goto(live_server.url)
        row = search_results(page).get_by_role("link", name=re.compile(TITLE))
        row.click()
        heading = preview(page).get_by_role("heading", name=TITLE)
        expect(heading).to_be_visible()
        expect(row).to_be_focused()

    def test_without_room_for_the_preview_a_result_opens_its_record(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(TABLET)
        page.goto(f"{live_server.url}/?q=social")
        expect(preview(page)).to_be_hidden()

        search_results(page).get_by_role(
            "link", name=re.compile(TITLE)
        ).click()
        expect(page.get_by_role("heading", level=1)).to_have_text(TITLE)
