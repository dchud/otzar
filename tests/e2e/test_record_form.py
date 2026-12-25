"""End-to-end tests: the record form's pickers.

A language and a role are chosen from a list. People, publishers,
subjects and shelves are suggested from the catalog, and adding a new
one is a choice of its own. What the form shows is what is saved.
"""

import pytest
from playwright.sync_api import expect

from catalog.models import Author, Record
from catalog.search import ensure_fts_table
from tests.e2e.conftest import add_new, choose, login, search_results


def _open(page, live_server, record=None):
    login(page, live_server)
    path = f"edit/{record.record_id}" if record else "new"
    page.goto(f"{live_server.url}/ingest/{path}/")


def _box(page, label):
    return page.get_by_role("combobox", name=label, exact=True)


def _save(page):
    page.get_by_role("button", name="Save changes").click()
    page.wait_for_url("**/catalog/**")


# How long a picker waits for the next letter before it asks for
# suggestions, in static/js/picker.js.
TYPING_PAUSE_MS = 150


class Suggestions:
    """The requests a page sends for a picker's suggestions."""

    def __init__(self, page):
        self._page = page
        self._sent = []
        page.on(
            "request",
            lambda request: (
                self._sent.append(request)
                if "/ingest/suggest/" in request.url
                else None
            ),
        )

    def settled(self):
        """Wait until a search the picker was waiting to make would have
        been sent, and every one it has sent has been answered. A list
        that an answer could open has had its chance once this returns.

        A timer the page starts now runs out after one of the same
        length started before it, so once it has, the picker's has too.
        """
        self._page.evaluate(
            "(pause) => new Promise((done) => setTimeout(done, pause))",
            TYPING_PAUSE_MS,
        )
        answered = 0
        while answered < len(self._sent):
            response = self._sent[answered].response()
            if response is not None:
                response.finished()
            answered += 1


@pytest.mark.django_db(transaction=True)
class TestRecordForm:
    def test_a_record_with_two_people_and_a_subject(
        self, page, live_server, staff_user
    ):
        ensure_fts_table()
        _open(page, live_server)
        page.get_by_label("Title", exact=True).fill("Sefer ha-Kuzari")
        add_new(page, "Add a person", "Halevi, Judah")
        choose(page, "Role for Halevi, Judah", "author")
        add_new(page, "Add a person", "Hirschfeld, Hartwig")
        choose(page, "Role for Hirschfeld, Hartwig", "translator")
        add_new(page, "Subject", "Jewish philosophy")
        choose(page, "Language", "Hebrew", typed="heb")
        page.get_by_role("button", name="Add record").click()
        added = page.get_by_role("status").filter(has_text="Added ")
        added.get_by_role("link", name="Sefer ha-Kuzari").click()

        article = page.get_by_role("article")
        for text in ("Halevi, Judah", "Jewish philosophy", "Hebrew"):
            expect(article.get_by_text(text).first).to_be_visible()
        expect(
            article.get_by_role("definition").filter(has_text="Hirschfeld")
        ).to_contain_text("translator")

        for query in ("Hirschfeld", "philosophy"):
            page.goto(f"{live_server.url}/?q={query}")
            expect(
                search_results(page).get_by_role(
                    "heading", name="Sefer ha-Kuzari"
                )
            ).to_be_visible()

    def test_a_wrong_name_is_replaced_and_takes_its_place(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        page.get_by_role("button", name="Remove Brown, John Seely").click()
        add_new(page, "Add a person", "Brown, J. S.")
        page.get_by_role("button", name="Move up Brown, J. S.").click()
        _save(page)
        assert [str(author) for author in sample_record.authors.all()] == [
            "Brown, J. S.",
            "Duguid, Paul",
        ]

    def test_a_book_moves_from_one_shelf_to_another(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        page.get_by_role("button", name="Remove Floor 1, Shelf A").click()
        add_new(page, "Shelf", "Floor 2, Shelf C")
        _save(page)
        assert [str(shelf) for shelf in sample_record.locations.all()] == [
            "Floor 2, Shelf C"
        ]

    def test_a_person_the_catalog_has_is_offered_and_used(
        self, page, live_server, staff_user, sample_record
    ):
        record = Record.objects.create(title="Another book")
        _open(page, live_server, record)
        _box(page, "Add a person").fill("duguid")
        offer = page.get_by_role("option", name="Duguid, Paul")
        expect(offer).to_contain_text("1 record")
        _box(page, "Add a person").press("Enter")
        _save(page)
        assert record.authors.get() == Author.objects.get(name="Duguid, Paul")

    def test_another_spelling_is_offered_and_the_one_typed_can_be_added(
        self, page, live_server, staff_user
    ):
        Record.objects.create(title="Poems").authors.add(
            Author.objects.create(name="Grade, Ḥayim")
        )
        record = Record.objects.create(title="Another book")
        _open(page, live_server, record)
        _box(page, "Add a person").fill("Grade, Chaim")
        expect(
            page.get_by_role("option", name="Grade, Ḥayim")
        ).to_contain_text("1 record")
        add_new(page, "Add a person", "Grade, Chaim")
        _save(page)
        assert record.authors.get().name == "Grade, Chaim"

    def test_a_new_person_can_be_given_a_name_in_latin_letters(
        self, page, live_server, staff_user
    ):
        record = Record.objects.create(title="Bukh")
        _open(page, live_server, record)
        add_new(page, "Add a person", "שלום עליכם")
        page.get_by_label("Name in Latin letters").fill("Sholem Aleichem")
        _save(page)
        assert record.authors.get().name_romanized == "Sholem Aleichem"


@pytest.mark.django_db(transaction=True)
class TestChoosingOnly:
    def test_a_language_not_on_the_list_cannot_be_saved(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        box = _box(page, "Language")
        box.fill("hebrw")
        expect(
            page.get_by_text("Nothing on the list matches “hebrw”.")
        ).to_be_visible()
        expect(page.get_by_role("listbox")).to_have_count(0)
        box.press("Enter")
        page.get_by_label("Edition").click()
        expect(page.get_by_text("“hebrw” has not been added.")).to_be_visible()

        page.get_by_role("button", name="Save changes").click()
        expect(box).to_be_focused()
        assert box.evaluate("box => box.validationMessage") == (
            "Choose from the list, or clear this box."
        )
        expect(page).to_have_url(
            f"{live_server.url}/ingest/edit/{sample_record.record_id}/"
        )

        box.fill("")
        _save(page)
        sample_record.refresh_from_db()
        assert sample_record.language == "eng"

    def test_a_language_is_changed_or_taken_off(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        choose(page, "Language", "Yiddish", typed="yid")
        expect(
            page.get_by_role("button", name="Remove English")
        ).to_have_count(0)
        _save(page)
        sample_record.refresh_from_db()
        assert sample_record.language == "yid"

        page.goto(f"{live_server.url}/ingest/edit/{sample_record.record_id}/")
        page.get_by_role("button", name="Remove Yiddish").click()
        _save(page)
        sample_record.refresh_from_db()
        assert sample_record.language == ""

    def test_enter_chooses_for_what_was_typed_however_fast(
        self, page, live_server, staff_user, sample_record
    ):
        """The languages in use are listed first, and Enter pressed before
        the answer to the typing has come must not choose from those."""
        _open(page, live_server, sample_record)
        suggestions = Suggestions(page)
        _box(page, "Language").click()
        page.keyboard.type("yid")
        page.keyboard.press("Enter")
        expect(
            page.get_by_role("button", name="Remove Yiddish")
        ).to_be_visible()
        # No answer that comes after the choice opens the list again.
        suggestions.settled()
        expect(page.get_by_role("listbox")).to_have_count(0)

    def test_enter_in_an_empty_box_chooses_nothing(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        box = _box(page, "Role for Duguid, Paul")
        box.click()
        expect(page.get_by_role("option", name="translator")).to_be_visible()
        box.press("Enter")
        expect(page.get_by_role("button", name="Remove author")).to_have_count(
            0
        )

        box.press("ArrowDown")
        box.press("Enter")
        expect(
            page.get_by_role("button", name="Remove author")
        ).to_be_visible()

    def test_enter_does_not_add_a_new_one(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        box = _box(page, "Subject")
        box.fill("Infromation")
        expect(
            page.get_by_role("option", name="Add “Infromation” as a new")
        ).to_be_visible()
        box.press("Enter")
        expect(
            page.get_by_role("button", name="Remove Infromation")
        ).to_have_count(0)

        box.press("ArrowDown")
        box.press("Enter")
        expect(
            page.get_by_role("button", name="Remove Infromation")
        ).to_be_visible()

    def test_the_common_roles_are_explained(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        _box(page, "Role for Duguid, Paul").click()
        expect(page.get_by_role("option", name="translator")).to_contain_text(
            "Put the text into another language"
        )

    def test_the_form_says_why_and_links_to_the_lists(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        for name in ("What each role means", "See the whole list"):
            link = page.get_by_role("link", name=name)
            expect(link).to_be_visible()
            # A new tab, so that what was typed is still there after.
            expect(link).to_have_attribute("target", "_blank")

    def test_leaving_a_box_closes_its_list(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        suggestions = Suggestions(page)
        _box(page, "Language").click()
        page.keyboard.type("a")
        page.get_by_label("Edition").click()
        suggestions.settled()
        expect(page.get_by_role("listbox")).to_have_count(0)

    def test_a_list_that_cannot_be_loaded_says_so(
        self, page, live_server, staff_user, sample_record
    ):
        _open(page, live_server, sample_record)
        page.route("**/ingest/suggest/**", lambda route: route.abort())
        _box(page, "Language").fill("yid")
        expect(
            page.get_by_text("The list could not be loaded.")
        ).to_be_visible()
