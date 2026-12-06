"""End-to-end tests for text that arrives in more than one Unicode form.

A name imported from a catalog and the same name typed into a form can
encode the same letters differently. The catalog stores one form, so
the two are one name.
"""

import unicodedata

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record
from catalog.search import ensure_fts_table, index_record
from tests.e2e.conftest import login

NAME = "Baḥya ben Joseph ibn Paḳuda"
IMPORTED_TITLE = "Ḥovot ha-levavot"
TYPED_TITLE = "Duties of the heart"


@pytest.fixture
def imported_record(db, staff_user):
    ensure_fts_table()
    record = Record.objects.create(title=IMPORTED_TITLE, created_by=staff_user)
    record.authors.add(Author.objects.create(name=NAME))
    index_record(record)
    return record


@pytest.mark.django_db(transaction=True)
class TestOneNameInTwoForms:
    def test_a_name_typed_in_the_other_form_is_the_same_author(
        self, page, live_server, imported_record
    ):
        typed = unicodedata.normalize("NFD", NAME)
        assert typed != NAME

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")
        page.get_by_label("Title", exact=True).fill(TYPED_TITLE)
        page.get_by_label("Author name", exact=True).fill(typed)
        page.get_by_role("button", name="Add record").click()

        expect(
            page.get_by_role("heading", level=1, name=TYPED_TITLE)
        ).to_be_visible()
        page.get_by_role("link", name=NAME).click()

        expect(page.get_by_role("heading", level=1, name=NAME)).to_be_visible()
        expect(page.get_by_text(IMPORTED_TITLE)).to_be_visible()
        expect(page.get_by_text(TYPED_TITLE)).to_be_visible()

        page.goto(f"{live_server.url}/browse/authors/")
        expect(page.get_by_role("link", name=NAME)).to_have_count(1)
