"""End-to-end tests for public browsing workflows."""

import re

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record, Subject
from catalog.search import index_record
from tests.e2e.conftest import search_results


@pytest.mark.django_db(transaction=True)
class TestHomePage:
    def test_home_loads(self, page, live_server):
        page.goto(live_server.url)
        expect(page.locator("h1")).to_contain_text("Catalog")

    def test_search_bar_present(self, page, live_server):
        page.goto(live_server.url)
        expect(
            page.locator("header").get_by_role(
                "searchbox", name="Search the catalog"
            )
        ).to_be_visible()

    def test_browse_links_present(self, page, live_server):
        page.goto(live_server.url)
        expect(page.get_by_role("link", name="Authors")).to_be_visible()
        expect(page.get_by_role("link", name="Titles")).to_be_visible()
        expect(page.get_by_role("link", name="Subjects")).to_be_visible()

    def test_records_are_listed_newest_first(
        self, page, live_server, sample_record
    ):
        newer = Record.objects.create(title="Added later")
        index_record(newer)
        page.goto(live_server.url)
        titles = search_results(page).get_by_role("heading", level=2)
        expect(titles.first).to_have_text("Added later")
        expect(titles.nth(1)).to_have_text("The social life of information")


@pytest.mark.django_db(transaction=True)
class TestBrowseLists:
    def entries(self, page, name):
        return page.get_by_role("list", name=name, exact=True)

    def test_browse_opens_on_the_authors(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/")
        expect(page.get_by_role("heading", level=1)).to_have_text("Authors")
        expect(
            page.get_by_role("link", name="Brown, John Seely 1 record")
        ).to_be_visible()

    def test_every_list_is_a_link_away(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/browse/")
        lists = page.get_by_role("navigation", name="Browse lists")
        for name, entry in (
            ("Titles", "The social life of information 2000"),
            ("Subjects", "Information society 1 record"),
            ("Publishers", "Harvard Business School Press 1 record"),
            ("Places", "Boston 1 record"),
            ("Dates", "2000s 1 record"),
            ("Shelves", "Floor 1, Shelf A 1 record"),
        ):
            lists.get_by_role("link", name=name).click()
            expect(page.get_by_role("heading", level=1)).to_have_text(name)
            expect(
                self.entries(page, name).get_by_role("link", name=entry)
            ).to_be_visible()
            expect(lists.locator("[aria-current]")).to_contain_text(name)

    @pytest.mark.parametrize(
        "path,label,entry",
        [
            ("authors", "Author", "Brown, John Seely"),
            ("subjects", "Subject", "Information society"),
            ("publishers", "Publisher", "Harvard Business School Press"),
            ("places", "Place", "Boston"),
            ("shelves", "Shelf", "Floor 1, Shelf A"),
        ],
    )
    def test_on_a_phone_an_entry_opens_its_records(
        self,
        page,
        live_server,
        sample_record,
        german_record,
        path,
        label,
        entry,
    ):
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{live_server.url}/browse/{path}/")
        page.get_by_role("link", name=entry).click()
        expect(search_results(page).get_by_role("heading")).to_have_text(
            ["The social life of information"]
        )
        expect(
            page.get_by_role("link", name=f"Remove filter: {label}, {entry}")
        ).to_be_visible()

    def test_on_a_phone_a_title_opens_its_record(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{live_server.url}/browse/titles/")
        page.get_by_role("link", name="The social life").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "The social life of information"
        )

    def test_on_a_wide_screen_an_entry_shows_its_records_beside_it(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{live_server.url}/browse/authors/")
        preview = page.get_by_role("complementary", name="Preview")
        expect(preview.get_by_role("heading")).to_have_text(
            "Brown, John Seely"
        )
        page.get_by_role("link", name="Duguid, Paul 1 record").click()
        expect(preview.get_by_role("heading")).to_have_text("Duguid, Paul")
        expect(
            preview.get_by_role("link", name="The social life of information")
        ).to_be_visible()

        page.reload()
        expect(preview.get_by_role("heading")).to_have_text("Duguid, Paul")
        preview.get_by_role("link", name="Open in the catalog").click()
        expect(
            page.get_by_role("link", name="Remove filter: Author, Duguid")
        ).to_be_visible()

    def test_an_entry_picked_with_the_keyboard_goes_to_its_records(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{live_server.url}/browse/authors/")
        row = page.get_by_role("link", name="Duguid, Paul 1 record")
        row.press("Enter")
        preview = page.get_by_role("complementary", name="Preview")
        expect(
            preview.get_by_role("heading", name="Duguid, Paul")
        ).to_be_focused()
        page.keyboard.press("Tab")
        expect(
            preview.get_by_role("link", name="The social life of information")
        ).to_be_focused()
        page.keyboard.press("Escape")
        expect(row).to_be_focused()

    def test_a_place_with_an_apostrophe_shows_its_records(
        self, page, live_server, staff_user
    ):
        for place in ("Aachen", 'Be\'er Sheva "North"'):
            Record.objects.create(
                title=f"Printed in {place}", place_of_publication=place
            )
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{live_server.url}/browse/places/")
        page.get_by_role("link", name="Be'er Sheva").click()
        preview = page.get_by_role("complementary", name="Preview")
        expect(
            preview.get_by_role("link", name="Printed in Be'er Sheva")
        ).to_be_visible()

    def test_typing_finds_a_heading_by_any_of_its_names(
        self, page, live_server, sample_record
    ):
        author = Author.objects.get(name="Duguid, Paul")
        author.variant_names = ["Dugéd, Pol"]
        author.save()
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{live_server.url}/browse/authors/")
        page.get_by_label("Find in authors").press_sequentially("duge")

        authors = self.entries(page, "Authors").get_by_role("link")
        expect(authors).to_have_count(1)
        expect(authors).to_contain_text("Duguid, Paul")
        expect(authors).to_contain_text("Dugéd, Pol")
        expect(page.get_by_role("status")).to_contain_text("1 of 2")
        expect(
            page.get_by_role("complementary", name="Preview").get_by_role(
                "heading"
            )
        ).to_have_text("Duguid, Paul")
        expect(page).to_have_url(re.compile(r"[?]find=duge$"))

        page.get_by_label("Find in authors").fill("dugguid")
        expect(authors).to_have_count(1)
        expect(authors).to_contain_text("Duguid, Paul")

        page.get_by_label("Find in authors").fill("nobody")
        page.get_by_role("link", name="Show all 2").click()
        expect(authors).to_have_count(2)

    def test_a_letter_narrows_a_long_list(self, page, live_server, db):
        for number in range(60):
            Record.objects.create(title=f"Book {number}")
        for title in ("«Kuzari»", "The Kaddish", "כוזרי"):
            Record.objects.create(title=title)
        page.goto(f"{live_server.url}/browse/titles/")
        titles = self.entries(page, "Titles").get_by_role("link")
        expect(titles).to_have_count(50)

        page.get_by_role("link", name="K", exact=True).click()
        expect(titles).to_have_count(1)
        expect(titles).to_contain_text("Kuzari")
        page.get_by_role("link", name="K, chosen; remove").click()
        expect(titles).to_have_count(50)

        page.get_by_role("link", name="כ", exact=True).click()
        expect(titles).to_have_count(1)
        expect(titles).to_contain_text("כוזרי")

    def test_the_letters_stay_inside_a_phone(self, page, live_server, db):
        for number in range(60):
            Record.objects.create(title=f"Title {number}")
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{live_server.url}/browse/titles/?letter=T")
        expect(
            page.get_by_role("link", name="T, chosen; remove")
        ).to_be_in_viewport()
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )

    def test_the_headings_with_most_records_come_first(
        self, page, live_server, sample_record, german_record
    ):
        german_record.subjects.add(
            Subject.objects.get(heading="Information technology")
        )
        page.goto(f"{live_server.url}/browse/subjects/")
        subjects = self.entries(page, "Subjects").get_by_role("link")
        expect(subjects.first).to_contain_text("Information society")
        page.get_by_label("Order").select_option("Most records first")
        expect(subjects.first).to_contain_text("Information technology")


@pytest.mark.django_db(transaction=True)
class TestRecordDetail:
    def test_record_detail_shows_all_fields(
        self, page, live_server, sample_record
    ):
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )
        expect(page.locator("h1")).to_contain_text(
            "The social life of information"
        )
        # Authors — use first() since name may appear in both original and romanized
        expect(
            page.get_by_role("link", name="Brown, John Seely").first
        ).to_be_visible()
        expect(
            page.get_by_role("link", name="Duguid, Paul").first
        ).to_be_visible()
        # Subjects
        expect(page.locator("text=Information society")).to_be_visible()
        # Identifiers
        expect(page.locator("text=0875847625")).to_be_visible()

    def test_record_detail_shows_language_name(
        self, page, live_server, sample_record
    ):
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )
        expect(page.get_by_role("article")).to_contain_text("In English.")

    def test_record_detail_shows_bibliographic_language_name(
        self, page, live_server, german_record
    ):
        """``ger`` is the MARC code for German and has no ISO 639-3 alpha_3."""
        page.goto(
            f"{live_server.url}/catalog/{german_record.record_id}/{german_record.slug}/"
        )
        expect(page.get_by_role("article")).to_contain_text("In German.")

    def test_record_detail_redirect_without_slug(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/catalog/{sample_record.record_id}/")
        # Should redirect to URL with slug
        expect(page).to_have_url(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )

    def test_record_detail_404(self, page, live_server, sample_record):
        resp = page.goto(f"{live_server.url}/catalog/otzar-nonexistent/")
        assert resp.status == 404
