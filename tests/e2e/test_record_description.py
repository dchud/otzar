"""End-to-end tests: what the catalog says of an edition, and what each
person did for it, from import to the record page and the edit form.
"""

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record
from catalog.search import ensure_fts_table, index_record
from ingest.models import ScanResult
from sources.marc import parse_record
from tests.candidates import marc_record
from tests.e2e.conftest import add_from_queue, choose, login, search_results
from tests.test_record_description import FIELDS

STATEMENT = "ירושלים : מוסד ביאליק, 1972"


@pytest.mark.django_db(transaction=True)
class TestRecordDescription:
    def test_an_import_brings_the_description_and_the_roles(
        self, page, live_server, staff_user
    ):
        ensure_fts_table()
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="9780805200751",
            candidate_records=[
                {**parse_record(marc_record(*FIELDS)), "source_catalog": "NLI"}
            ],
            scanned_by=staff_user,
        )
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        card = page.get_by_role("article", name=", from the ")
        for text in ("(translator)", "Rev. ed.", "xv, 322 p.", STATEMENT):
            expect(card).to_contain_text(text)
        add_from_queue(page, live_server)

        record = Record.objects.get()
        page.goto(f"{live_server.url}/catalog/{record.record_id}/")
        article = page.get_by_role("article")
        for text in (
            "Rev. ed.",
            "xv, 322 p.",
            "A philosophical dialogue.",
            STATEMENT,
        ):
            expect(
                article.get_by_role("definition").filter(has_text=text)
            ).to_be_visible()
        expect(
            article.get_by_role("definition").filter(
                has_text="Translated from the Arabic."
            )
        ).to_be_visible()
        expect(
            article.get_by_role("definition").filter(has_text="Hirschfeld")
        ).to_contain_text("translator")
        expect(
            article.get_by_role("link", name="Gross, William L.")
        ).to_have_count(0)

    def test_a_publisher_is_searchable_in_the_books_script(
        self, page, live_server, db
    ):
        ensure_fts_table()
        record = Record.objects.create(
            title="Sefer ha-Kuzari", publication_statement=STATEMENT
        )
        index_record(record)
        page.goto(f"{live_server.url}/?q=ביאליק")
        expect(
            search_results(page).get_by_role("heading", name="Sefer ha-Kuzari")
        ).to_be_visible()

    def test_a_cataloger_can_correct_them(self, page, live_server, staff_user):
        ensure_fts_table()
        record = Record.objects.create(
            title="Sefer ha-Kuzari",
            edition="Frist edition",
            physical_description="322 p.",
            catalog_notes="Includes an index.",
        )
        record.add_contributor(
            Author.objects.create(name="Hirschfeld, Hartwig"), ["trl"]
        )
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/edit/{record.record_id}/")
        expect(
            page.get_by_role("button", name="Remove translator")
        ).to_be_visible()

        choose(page, "Role for Hirschfeld, Hartwig", "editor")
        page.get_by_label("Edition").fill("First edition")
        page.get_by_label("Physical description").fill("xv, 322 p.")
        page.get_by_label("Summary").fill("A dialogue with the king.")
        page.get_by_label("Catalog notes").fill(
            "Includes an index.\nTranslated from the Arabic."
        )
        page.get_by_label("Publication statement").fill(STATEMENT)
        page.get_by_role("button", name="Save changes").click()

        article = page.get_by_role("article")
        for text in (
            "First edition",
            "xv, 322 p.",
            "A dialogue with the king.",
            STATEMENT,
        ):
            expect(
                article.get_by_role("definition").filter(has_text=text)
            ).to_be_visible()
        expect(
            article.get_by_text("Translated from the Arabic.")
        ).to_be_visible()
        expect(
            article.get_by_role("definition").filter(has_text="Hirschfeld")
        ).to_contain_text("translator, editor")

    def test_a_role_can_be_given_in_the_admin(
        self, page, live_server, django_user_model
    ):
        django_user_model.objects.create_superuser(
            username="testadmin", password="testpass123", email="a@example.com"
        )
        ensure_fts_table()
        record = Record.objects.create(title="Sefer ha-Kuzari")
        record.add_contributor(Author.objects.create(name="Baneth, D. H."))
        login(page, live_server, username="testadmin")
        page.goto(
            f"{live_server.url}/admin/catalog/record/{record.pk}/change/"
        )
        page.get_by_label("Roles").first.fill("editor; translator")
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_url(f"{live_server.url}/admin/catalog/record/")

        page.goto(f"{live_server.url}/catalog/{record.record_id}/")
        expect(
            page.get_by_role("definition").filter(has_text="Baneth")
        ).to_contain_text("editor, translator")
