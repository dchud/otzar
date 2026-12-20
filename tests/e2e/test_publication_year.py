"""End-to-end tests for the publication year: how much of it is known,
and the decades a reader can browse by."""

import re

import pytest
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import login, search_results


@pytest.mark.django_db(transaction=True)
class TestYearKnownToTheDecade:
    def test_lists_show_the_decade_and_the_record_the_printed_date(
        self, page, live_server, sample_record
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/edit/{sample_record.record_id}/")
        page.get_by_label("Year", exact=True).fill("1957")
        page.get_by_label("Known to the").select_option(label="Decade")
        page.get_by_label("Date as printed").fill("[195-?]")
        page.get_by_role("button", name="Save changes").click()
        page.wait_for_url("**/catalog/**", timeout=10000)

        expect(page.get_by_text("[195-?]")).to_be_visible()

        page.goto(live_server.url)
        row = search_results(page).get_by_role(
            "link", name=re.compile("The social life of information")
        )
        expect(row).to_contain_text("1950s")


@pytest.mark.django_db(transaction=True)
class TestDecades:
    @pytest.fixture
    def dated(self, db):
        ensure_fts_table()
        for title, year in [
            ("Recent study", 2015),
            ("Mid-century novel", 1957),
            ("Early manuscript", 950),
        ]:
            index_record(
                Record.objects.create(title=title, date_of_publication=year)
            )

    def test_the_decades_run_in_order_of_their_years(
        self, page, live_server, dated
    ):
        page.goto(f"{live_server.url}/browse/dates/")
        decades = page.get_by_role("list", name="Dates").get_by_role("link")
        expect(decades).to_have_text(
            [re.compile(rf"^\s*{year}s\b") for year in (950, 1950, 2010)]
        )

    def test_a_decade_opens_the_catalog_filtered_to_it(
        self, page, live_server, dated
    ):
        page.goto(f"{live_server.url}/browse/dates/")
        page.get_by_role("link", name="950s 1 record", exact=True).click()
        page.get_by_role("link", name="Open in the catalog").click()

        expect(page).to_have_url(re.compile(r"[?&]decade=950\b"))
        titles = search_results(page).get_by_role("heading", level=2)
        expect(titles).to_have_text(["Early manuscript"])
