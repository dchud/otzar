"""End-to-end tests for a record's page: the card, what folds, the way
back to the list it was opened from, the actions, and a phone."""

import pytest
from playwright.sync_api import expect

from catalog.models import (
    Author,
    ExternalIdentifier,
    Record,
    Series,
    SeriesVolume,
    Subject,
)
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import login, search_results

PHONE = {"width": 390, "height": 844}


def open_record(page, live_server, record):
    page.goto(f"{live_server.url}/catalog/{record.record_id}/")


@pytest.fixture
def shelf_of_three(db, staff_user):
    """Three records one search finds, the oldest first by year."""
    ensure_fts_table()
    records = []
    for title, year in (
        ("Midrash Rabbah", 1878),
        ("Midrash Tanhuma", 1885),
        ("Midrash Tehillim", 1891),
    ):
        record = Record.objects.create(
            title=title, date_of_publication=year, created_by=staff_user
        )
        index_record(record)
        records.append(record)
    return records


@pytest.mark.django_db(transaction=True)
class TestTheCard:
    def test_the_description_runs_on_without_labels(
        self, page, live_server, sample_record
    ):
        open_record(page, live_server, sample_record)
        card = page.get_by_role("article")
        expect(card).to_contain_text(
            "Boston : Harvard Business School Press, 2000."
        )
        # Each part still has a name for a screen reader.
        expect(
            card.get_by_role("term").filter(has_text="Published")
        ).to_have_css("position", "absolute")
        subjects = card.get_by_role("definition").filter(
            has_text="Information society"
        )
        expect(subjects).to_contain_text("1.")
        expect(subjects).to_contain_text("2.")

    def test_numbers_keep_their_labels(self, page, live_server, sample_record):
        open_record(page, live_server, sample_record)
        card = page.get_by_role("article")
        expect(card.get_by_text("ISBN", exact=True)).to_be_visible()
        expect(card.get_by_text("0875847625")).to_be_visible()
        expect(
            card.get_by_role("link", name="99049068 at the Library of")
        ).to_be_visible()

    def test_a_long_run_of_isbns_opens_from_the_first_few(
        self, page, live_server, sample_record
    ):
        for n in range(16):
            ExternalIdentifier.objects.create(
                record=sample_record,
                identifier_type="ISBN",
                value=f"97814226{n:05}",
            )
        open_record(page, live_server, sample_record)
        last = page.get_by_text("9781422600015")
        expect(page.get_by_text("9781422600002")).to_be_visible()
        expect(last).to_be_hidden()

        page.get_by_role("button", name="See 14 more ISBN").click()
        expect(last).to_be_visible()
        page.get_by_role("button", name="Show fewer ISBN").click()
        expect(last).to_be_hidden()

    def test_long_notes_open_from_their_first_lines(
        self, page, live_server, sample_record
    ):
        sample_record.catalog_notes = "\n".join(
            f"Contents, part {n}." for n in range(1, 41)
        )
        sample_record.save()
        open_record(page, live_server, sample_record)
        notes = page.get_by_text("Contents, part 1.")
        folded = notes.bounding_box()["height"]

        page.get_by_role("button", name="Show all the notes").click()
        expect(page.get_by_role("button", name="Show less")).to_be_visible()
        assert notes.bounding_box()["height"] > folded * 4

    def test_the_volumes_of_a_set_link_to_each_other(
        self, page, live_server, shelf_of_three
    ):
        first, second, _ = shelf_of_three
        series = Series.objects.create(
            title="Midrashim", kind=Series.KIND_WORK
        )
        for number, record in (("1", first), ("2", second)):
            SeriesVolume.objects.create(
                series=series, record=record, volume_number=number
            )
        SeriesVolume.objects.create(
            series=series, volume_number="3", held=False
        )
        open_record(page, live_server, first)
        expect(page.get_by_text("dashed: not held")).to_be_visible()
        page.get_by_role("link", name="2", exact=True).click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "Midrash Tanhuma"
        )

    def test_the_source_record_opens(self, page, live_server, sample_record):
        sample_record.source_marc = {"fields": [{"001": "ocm41565060"}]}
        sample_record.save()
        open_record(page, live_server, sample_record)
        field = page.get_by_text("ocm41565060")
        expect(field).to_be_hidden()
        page.get_by_text("Record from the Library of Congress").click()
        expect(field).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestTheWayBack:
    def test_a_result_leads_through_the_list_and_back(
        self, page, live_server, shelf_of_three
    ):
        page.goto(f"{live_server.url}/search/?q=midrash&sort=year-asc")
        search_results(page).get_by_role(
            "heading", name="Midrash Rabbah"
        ).click()
        # A wide screen shows the record beside the list first.
        page.get_by_role("link", name="Open record").click()

        bar = page.get_by_role("navigation", name="Record")
        heading = page.get_by_role("heading", level=1)
        expect(heading).to_have_text("Midrash Rabbah")
        expect(bar).to_contain_text("1 of 3")
        expect(bar.get_by_role("link", name="Previous")).to_have_count(0)

        bar.get_by_role("link", name="Next record").click()
        expect(heading).to_have_text("Midrash Tanhuma")
        expect(bar).to_contain_text("2 of 3")
        bar.get_by_role("link", name="Next record").click()
        expect(heading).to_have_text("Midrash Tehillim")
        expect(bar.get_by_role("link", name="Next")).to_have_count(0)
        bar.get_by_role("link", name="Previous record").click()
        expect(heading).to_have_text("Midrash Tanhuma")

        bar.get_by_role("link", name="3 results for “midrash”").click()
        expect(
            page.get_by_role("heading", name="3 results for “midrash”")
        ).to_be_visible()
        # The record last read is the one picked out.
        expect(
            page.get_by_role("complementary", name="Preview")
        ).to_contain_text("Midrash Tanhuma")

    def test_an_edit_keeps_the_place_in_the_list(
        self, page, live_server, shelf_of_three
    ):
        login(page, live_server)
        record = shelf_of_three[1]
        query = "from=search&q=midrash&sort=year-asc"
        page.goto(
            f"{live_server.url}/catalog/{record.record_id}/{record.slug}/"
            f"?{query}"
        )
        bar = page.get_by_role("navigation", name="Record")
        bar.get_by_role("link", name="Edit").click()
        page.get_by_role("link", name="Cancel").click()
        expect(bar).to_contain_text("2 of 3")

        bar.get_by_role("link", name="Edit").click()
        page.get_by_label("Subtitle").fill("Buber edition")
        page.get_by_role("button", name="Save changes").click()
        expect(page.get_by_text("Buber edition")).to_be_visible()
        expect(bar).to_contain_text("2 of 3")

    def test_the_front_page_is_a_list_too(
        self, page, live_server, shelf_of_three
    ):
        page.set_viewport_size(PHONE)
        page.goto(live_server.url)
        search_results(page).get_by_role(
            "heading", name="Midrash Tanhuma"
        ).click()
        bar = page.get_by_role("navigation", name="Record")
        expect(bar).to_contain_text("2 of 3")
        bar.get_by_role("link", name="Catalog").click()
        expect(
            search_results(page).get_by_role("heading", name="Midrash Tanhuma")
        ).to_be_in_viewport()

    def test_a_record_opened_on_its_own_has_no_list(
        self, page, live_server, sample_record
    ):
        open_record(page, live_server, sample_record)
        expect(page.get_by_role("navigation", name="Record")).to_have_count(0)


@pytest.mark.django_db(transaction=True)
class TestTheLanguageOfTheText:
    """What a screen reader picks a voice by."""

    def test_each_form_of_a_title_is_marked(self, page, live_server, db):
        record = Record.objects.create(
            title="משנה תורה",
            title_romanized="Mishneh Torah",
            language="heb",
        )
        open_record(page, live_server, record)
        title = page.get_by_role("heading", level=1)
        assert title.evaluate("el => el.closest('[lang]').lang") == "he"
        romanized = page.get_by_text("Mishneh Torah", exact=True)
        expect(romanized).to_have_attribute("lang", "he-Latn")

    def test_a_result_is_marked(self, page, live_server, sample_record):
        german = Record.objects.create(title="Der Zauberberg", language="ger")
        index_record(german)
        page.goto(live_server.url)
        expect(
            search_results(page).get_by_role("heading", name="Der Zauberberg")
        ).to_have_attribute("lang", "de")


@pytest.mark.django_db(transaction=True)
class TestRelatedRecords:
    def test_the_rest_of_an_authors_works_open_in_search(
        self, page, live_server, sample_record
    ):
        author = Author.objects.get(name="Duguid, Paul")
        sample_record.authors.set([author])
        for n in range(4):
            record = Record.objects.create(title=f"Work {n}")
            record.authors.add(author)
            index_record(record)
        open_record(page, live_server, sample_record)
        expect(
            page.get_by_role("heading", name="Also by Duguid, Paul")
        ).to_be_visible()

        # The number is the one the link opens, this record included.
        page.get_by_role("link", name="All 5 by Duguid, Paul").click()
        expect(search_results(page).get_by_role("listitem")).to_have_count(5)
        page.get_by_role(
            "link", name="Remove filter: Author, Duguid, Paul"
        ).click()
        expect(page).to_have_url(f"{live_server.url}/")

    def test_a_record_on_the_same_subject_opens(
        self, page, live_server, sample_record
    ):
        related = Record.objects.create(title="Community of Practice")
        related.subjects.add(
            Subject.objects.get(heading="Information society")
        )
        open_record(page, live_server, sample_record)
        expect(
            page.get_by_role("heading", name="Also on the same subjects")
        ).to_be_visible()
        page.get_by_role("link", name="Community of Practice").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "Community of Practice"
        )


@pytest.mark.django_db(transaction=True)
class TestActions:
    def test_staff_delete_a_record_from_the_menu(
        self, page, live_server, sample_record
    ):
        login(page, live_server)
        open_record(page, live_server, sample_record)
        delete = page.get_by_role("button", name="Delete record")
        expect(delete).to_be_hidden()
        page.get_by_role("button", name="More").click()
        expect(
            page.get_by_role("link", name="Open in the admin")
        ).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        delete.click()
        page.wait_for_url(f"{live_server.url}/")
        assert not Record.objects.exists()

    def test_a_record_called_delete_can_be_read(
        self, page, live_server, staff_user
    ):
        record = Record.objects.create(title="Delete")
        login(page, live_server)
        open_record(page, live_server, record)
        expect(page).to_have_url(
            f"{live_server.url}/catalog/{record.record_id}/delete/"
        )
        expect(page.get_by_role("heading", level=1)).to_have_text("Delete")
        assert Record.objects.exists()

    def test_a_cataloger_can_edit_and_not_delete(
        self, page, live_server, sample_record, django_user_model
    ):
        django_user_model.objects.create_user(
            username="cataloger", password="testpass123"
        )
        login(page, live_server, username="cataloger")
        open_record(page, live_server, sample_record)
        expect(page.get_by_role("link", name="Edit")).to_be_visible()
        expect(page.get_by_role("button", name="More")).to_have_count(0)


@pytest.mark.django_db(transaction=True)
class TestOnAPhone:
    @pytest.mark.parametrize("width", [320, 390])
    def test_the_page_fits_and_the_bar_is_one_row(
        self, page, live_server, shelf_of_three, width
    ):
        page.set_viewport_size({"width": width, "height": 844})
        login(page, live_server)
        page.goto(f"{live_server.url}/search/?q=midrash&sort=year-asc")
        search_results(page).get_by_role(
            "heading", name="Midrash Tanhuma"
        ).click()
        bar = page.get_by_role("navigation", name="Record")
        tops = {
            round(control.bounding_box()["y"])
            for control in (
                bar.get_by_role("link", name="Next record"),
                bar.get_by_role("link", name="Edit"),
                bar.get_by_role("button", name="More"),
            )
        }
        assert len(tops) == 1
        assert page.evaluate(
            "document.documentElement.scrollWidth"
            " <= document.documentElement.clientWidth"
        )

    def test_the_shelf_comes_before_the_description(
        self, page, live_server, sample_record
    ):
        page.set_viewport_size(PHONE)
        open_record(page, live_server, sample_record)
        card = page.get_by_role("article")
        shelf = card.get_by_text("Floor 1, Shelf A")
        expect(shelf).to_be_visible()
        author = card.get_by_role("link", name="Duguid, Paul")
        assert shelf.bounding_box()["y"] < author.bounding_box()["y"]
