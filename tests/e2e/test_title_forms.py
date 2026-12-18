"""End-to-end tests: a record leads with the title as it is on the book,
with the romanized title beneath it, whichever catalog it came from.
"""

import re

import pytest
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from sources.marc import extract_marc_records, parse_record
from tests import test_marc as marc_fixtures
from tests.e2e.conftest import login, search_results

HEBREW = "איש ההלכה / מסה פילוסופי"
ROMANIZED = "Halakhic man / a philosophical essay"


@pytest.fixture
def import_record(page, live_server, staff_user):
    """Confirm the first record of an SRU response from the queue and
    return what was stored."""

    def confirm(sru_xml):
        ensure_fts_table()
        candidate = parse_record(extract_marc_records(sru_xml)[1][0])
        scan = ScanResult.objects.create(
            scan_type="isbn",
            isbn="9789650716745",
            candidate_records=[candidate],
            scanned_by=staff_user,
        )
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.locator(f"#scan-{scan.pk}-row-0").click()
        page.get_by_role("button", name="Confirm").click()
        expect(page.locator(f"#scan-{scan.pk}-row-0")).to_have_count(0)
        return Record.objects.get()

    return confirm


@pytest.mark.django_db(transaction=True)
class TestTitleForms:
    def test_a_title_romanized_by_its_catalog_leads_with_the_hebrew(
        self, page, live_server, import_record
    ):
        """The Library of Congress puts the romanization in 245."""
        record = import_record(marc_fixtures.LC_SRU_XML)
        page.goto(f"{live_server.url}/catalog/{record.record_id}/")

        expect(page.get_by_role("heading", level=1)).to_have_text(HEBREW)
        expect(page.get_by_text(ROMANIZED, exact=True)).to_be_visible()

    def test_a_search_in_latin_letters_finds_the_hebrew_title(
        self, page, live_server, import_record
    ):
        import_record(marc_fixtures.LC_SRU_XML)
        page.goto(f"{live_server.url}/?q=halakhic")

        expect(
            search_results(page).get_by_role("heading", name=HEBREW)
        ).to_be_visible()

    def test_a_hebrew_title_with_no_romanization_shows_once(
        self, page, live_server, import_record
    ):
        """The National Library of Israel puts the Hebrew in 245."""
        record = import_record(marc_fixtures.NLI_SRU_XML)
        page.goto(f"{live_server.url}/catalog/{record.record_id}/")

        heading = page.get_by_role("heading", level=1)
        expect(heading).to_have_text(record.title)
        expect(heading).to_have_text(re.compile("[א-ת]"))
        expect(page.get_by_text(record.title, exact=True)).to_have_count(1)
