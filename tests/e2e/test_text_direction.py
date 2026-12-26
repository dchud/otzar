"""End-to-end tests for the direction catalog values are shown in.

Each value takes the direction of its first strong character. A title
and anything else that wraps aligns to the start of its own script; a
short value in a column of fields is isolated and keeps the column's
alignment.
"""

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import expect

from catalog.models import (
    Author,
    Location,
    Publisher,
    Record,
    Series,
    SeriesVolume,
)
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import login, search_results

HEBREW_TITLE = "תורה נביאים וכתובים"
ROMANIZED_TITLE = "Torah, Neviʼim u-Khetuvim"
PART_NUMBER = "כרך ב"
PART_TITLE = "ספר שמות"
PUBLISHER = "מוסד הרב קוק"
ARABIC_TITLE = "السياسة في الحرب العالمية"


@pytest.fixture
def hebrew_record(db, staff_user):
    ensure_fts_table()
    record = Record.objects.create(
        title=HEBREW_TITLE,
        title_romanized=ROMANIZED_TITLE,
        volume_part_number=PART_NUMBER,
        volume_part_title=PART_TITLE,
        date_of_publication=1962,
        language="heb",
        created_by=staff_user,
    )
    record.authors.add(
        Author.objects.create(
            name="קאסוטו, משה", name_romanized="Cassuto, Moshe"
        )
    )
    record.publishers.add(
        Publisher.objects.create(name=PUBLISHER, place="ירושלים")
    )
    index_record(record)
    return record


@pytest.fixture
def arabic_record(db, staff_user):
    ensure_fts_table()
    record = Record.objects.create(
        title=ARABIC_TITLE, language="ara", created_by=staff_user
    )
    index_record(record)
    return record


def record_url(live_server, record):
    return f"{live_server.url}/catalog/{record.record_id}/{record.slug}/"


@pytest.mark.django_db(transaction=True)
class TestRecordPage:
    def test_a_hebrew_title_reads_right_to_left(
        self, page, live_server, hebrew_record
    ):
        page.goto(record_url(live_server, hebrew_record))
        heading = page.get_by_role("heading", level=1)
        expect(heading).to_have_text(HEBREW_TITLE)
        expect(heading).to_have_css("direction", "rtl")

    def test_an_arabic_title_reads_right_to_left(
        self, page, live_server, arabic_record
    ):
        page.goto(record_url(live_server, arabic_record))
        expect(page.get_by_role("heading", level=1)).to_have_css(
            "direction", "rtl"
        )

    def test_the_romanized_title_reads_left_to_right(
        self, page, live_server, hebrew_record
    ):
        page.goto(record_url(live_server, hebrew_record))
        expect(page.get_by_text(ROMANIZED_TITLE)).to_have_css(
            "direction", "ltr"
        )

    def test_a_hebrew_reader_meets_the_volume_number_first(
        self, page, live_server, hebrew_record
    ):
        page.goto(record_url(live_server, hebrew_record))
        number = page.get_by_text(PART_NUMBER, exact=True)
        part_title = page.get_by_text(PART_TITLE, exact=True)
        expect(number).to_be_visible()
        # Read right to left, the number is the first thing on the line.
        assert number.bounding_box()["x"] > part_title.bounding_box()["x"]

    def test_a_hebrew_publisher_keeps_the_column(
        self, page, live_server, hebrew_record
    ):
        page.goto(record_url(live_server, hebrew_record))
        name = page.get_by_text(PUBLISHER, exact=True)
        expect(name).to_have_css("direction", "rtl")
        # The value is isolated, not realigned: the paragraph it opens
        # starts where the card's other paragraphs do.
        author = page.get_by_role("link", name="קאסוטו, משה")
        paragraph = page.get_by_role("definition").filter(has_text=PUBLISHER)
        assert (
            abs(author.bounding_box()["x"] - paragraph.bounding_box()["x"]) < 2
        )
        expect(paragraph).to_have_css("text-align", "start")
        expect(paragraph).to_have_css("direction", "ltr")

    def test_a_short_hebrew_dedication_starts_beside_its_label(
        self, page, live_server, hebrew_record
    ):
        hebrew_record.dedication_text = "למשה, באהבה"
        hebrew_record.save()
        page.set_viewport_size({"width": 800, "height": 900})
        page.goto(record_url(live_server, hebrew_record))
        label = page.get_by_text("Dedication", exact=True).bounding_box()
        text = page.get_by_text(hebrew_record.dedication_text).bounding_box()
        assert text["x"] - (label["x"] + label["width"]) < 40


@pytest.mark.django_db(transaction=True)
class TestLists:
    def test_a_hebrew_search_result_reads_right_to_left(
        self, page, live_server, hebrew_record, sample_record
    ):
        page.goto(f"{live_server.url}/search/?q=תורה")
        result = search_results(page).get_by_role(
            "heading", level=2, name=HEBREW_TITLE
        )
        expect(result).to_have_css("direction", "rtl")

    def test_title_browse_gives_each_entry_its_own_direction(
        self, page, live_server, hebrew_record, sample_record
    ):
        page.goto(f"{live_server.url}/browse/titles/")
        titles = page.get_by_role("list", name="Titles")
        expect(titles.get_by_text(HEBREW_TITLE, exact=True)).to_have_css(
            "direction", "rtl"
        )
        expect(
            titles.get_by_text("The social life of information", exact=True)
        ).to_have_css("direction", "ltr")


def _x_after(name):
    """Where the text after *name*, in the same line, starts."""
    return name.evaluate(
        """element => {
            const range = document.createRange();
            range.selectNodeContents(element.nextSibling);
            return range.getBoundingClientRect().x;
        }"""
    )


@pytest.mark.django_db(transaction=True)
class TestNamesInALine:
    """A name in Hebrew in a line of English keeps the line's
    punctuation and numbers on their side of it."""

    def test_volumes_missing_from_a_set_keep_their_order(
        self, page, live_server, db
    ):
        series = Series.objects.create(title="Talmud", kind=Series.KIND_WORK)
        SeriesVolume.objects.create(
            series=series,
            volume_number="1",
            record=Record.objects.create(title="Berakhot"),
        )
        for number in ("3", "מפתח", "אינדקס"):
            SeriesVolume.objects.create(
                series=series, volume_number=number, held=False
            )
        page.goto(f"{live_server.url}/browse/series/{series.pk}/")

        expect(
            page.get_by_text("Missing: 2–3, אינדקס, מפתח", exact=True)
        ).to_be_visible()
        first = page.get_by_text("אינדקס", exact=True)
        second = page.get_by_text("מפתח", exact=True)
        expect(first).to_have_css("direction", "rtl")
        # Read left to right, as the line is, the one named first is
        # first, and the comma between them stays after it.
        assert first.bounding_box()["x"] < second.bounding_box()["x"]
        assert _x_after(first) > first.bounding_box()["x"]

    def test_a_shelf_to_merge_has_its_count_after_its_name(
        self, page, live_server, db
    ):
        User.objects.create_superuser("testadmin", password="testpass123")
        cellar = Location.objects.create(label="מרתף")
        Location.objects.create(label="Hall")
        for title in ("One", "Two", "Three"):
            Record.objects.create(title=title).locations.add(cellar)
        login(page, live_server)
        page.goto(f"{live_server.url}/admin/catalog/location/")
        for shelf in ("מרתף", "Hall"):
            page.get_by_role(
                "checkbox", name=f"Select this object for an action - {shelf}"
            ).check()
        page.get_by_role("combobox", name="Action").select_option(
            label="Merge selected shelves into one"
        )
        page.get_by_role("button", name="Run").click()

        expect(
            page.get_by_role("radio", name="מרתף (3 records)")
        ).to_be_visible()
        # The radio is on the page the form posted to, which can be laid
        # out before its stylesheets arrive; positions are measured once
        # they have.
        page.wait_for_load_state()
        name = page.get_by_text("מרתף", exact=True)
        expect(name).to_have_css("direction", "rtl")
        assert _x_after(name) > name.bounding_box()["x"]
