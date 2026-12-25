"""End-to-end tests for the review queue."""

import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from playwright.sync_api import expect

from catalog.models import Location, Record
from catalog.search import ensure_fts_table, index_record
from ingest.models import ScanResult
from ingest.views import LONG_PENDING_DAYS
from sources.marc import parse_record
from tests.candidates import answers, marc_record, named, published_by
from tests.e2e.conftest import add_new, login

CANDIDATE = {
    "title": "Biblia Hebraica Stuttgartensia",
    "title_romanized": "Torah, Neviim u-Khetuvim",
    "authors": [named("Elliger, Karl"), named("Rudolph, Wilhelm")],
    "date": "1994-2003",
    "publishers": [published_by("Deutsche Bibelgesellschaft", "Stuttgart")],
    "place": "Stuttgart",
    "language": "ger",
    "series_title": "Biblia Hebraica",
    "series_volume": "4",
    "subjects": ["Bible. Old Testament -- Criticism"],
    "lccn": "75950123",
    "source_catalog": "NLI",
}


# What a row of the queue is headed by: the title found, or the number.
HEADINGS = {
    "9783438052285": "Biblia Hebraica Stuttgartensia",
    "9780000000002": "ISBN 9780000000002",
    "9780000000099": "Biblia Hebraica Stuttgartensia",
}


@pytest.fixture
def queued_scan(db, staff_user):
    ensure_fts_table()
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9783438052285",
        candidate_records=[CANDIDATE],
        scanned_by=staff_user,
    )


@pytest.fixture
def empty_scan(db, staff_user):
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9780000000002",
        candidate_records=[],
        scanned_by=staff_user,
    )


@pytest.fixture
def old_scan(db, staff_user):
    """A scan well past LONG_PENDING_DAYS -- old enough that whoever
    took it has plainly moved on."""
    scan = ScanResult.objects.create(
        scan_type="isbn",
        isbn="9780000000099",
        candidate_records=[CANDIDATE],
        scanned_by=staff_user,
    )
    ScanResult.objects.filter(pk=scan.pk).update(
        created_at=timezone.now() - timedelta(days=LONG_PENDING_DAYS + 5)
    )
    scan.refresh_from_db()
    return scan


def _row(page, scan):
    return page.get_by_role("article", name=HEADINGS[scan.isbn], exact=True)


@pytest.mark.django_db(transaction=True)
class TestQueueRows:
    def test_the_first_scan_is_open_and_the_rest_are_closed(
        self, page, live_server, staff_user, old_scan, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        cards = page.get_by_role(
            "article", name="from the National Library of Israel"
        )
        expect(cards).to_have_count(1)
        for line in (
            "Elliger, Karl; Rudolph, Wilhelm",
            "Stuttgart : Deutsche Bibelgesellschaft, 1994-2003.",
            "(Biblia Hebraica ; 4).",
            "In German.",
            "Bible. Old Testament -- Criticism",
        ):
            expect(cards).to_contain_text(line)
        # The old one was scanned first, so it is below.
        page.get_by_text("1 record from the National").nth(1).click()
        expect(cards).to_have_count(2)

    def test_a_closed_row_brings_its_records_when_opened(
        self, page, live_server, staff_user, old_scan, queued_scan
    ):
        """Only the open row's records are on the page at first. The
        others are fetched when their row is opened, and are added from
        as the first are."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        rows = page.get_by_role(
            "article", name="Biblia Hebraica Stuttgartensia", exact=True
        )
        expect(rows).to_have_count(2)
        expect(rows.nth(1)).to_contain_text("1 record from the National")
        use = page.get_by_role(
            "link", name="Use this record", include_hidden=True
        )
        expect(use).to_have_count(1)

        rows.nth(1).get_by_text("1 record from the National").click()
        expect(use).to_have_count(2)
        rows.nth(1).get_by_role("link", name="Use this record").click()
        page.get_by_role("button", name="Add to catalog").click()

        expect(page.get_by_role("status")).to_contain_text("Added ")
        old_scan.refresh_from_db()
        queued_scan.refresh_from_db()
        assert (old_scan.status, queued_scan.status) == (
            "confirmed",
            "pending",
        )

    def test_a_row_closes_again(
        self, page, live_server, staff_user, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        use = page.get_by_role("link", name="Use this record")
        expect(use).to_be_visible()
        page.get_by_text("1 record from the National").click()
        expect(use).to_be_hidden()

    def test_the_marc_opens_in_the_card(
        self, page, live_server, staff_user, queued_scan
    ):
        queued_scan.candidate_records = [
            parse_record(
                marc_record(
                    ("245", "$aBiblia Hebraica."),
                    ("500", "$aPrefatory matter in German."),
                )
            )
        ]
        queued_scan.save()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        fields = page.get_by_role("table", name="MARC record fields")
        expect(fields).to_have_count(0)
        page.get_by_text("Notes and MARC").click()
        expect(fields.get_by_role("row")).to_have_count(2)
        expect(fields).to_contain_text("Prefatory matter in German.")

    def test_a_title_is_shown_without_the_marks_a_catalog_left_in_it(
        self, page, live_server, staff_user, queued_scan
    ):
        """Two embeddings were left open at its end, and a mark sits
        beside the colon."""
        queued_scan.candidate_records = [
            {
                **parse_record(
                    marc_record(
                        ("245", '$a2 ניגוני חב"ד :\u200f$bהקלטות\u202a\u202a')
                    )
                ),
                "source_catalog": "NLI",
            }
        ]
        queued_scan.save()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        card = page.get_by_role(
            "article", name="from the National Library of Israel"
        )
        expect(card).to_contain_text('2 ניגוני חב"ד : הקלטות')
        assert not {"\u200f", "\u202a"} & set(card.text_content())


@pytest.mark.django_db(transaction=True)
class TestTwoRecordsForOneBook:
    def test_what_they_disagree_on_is_named_and_marked(
        self, page, live_server, staff_user, queued_scan
    ):
        queued_scan.candidate_records = [
            {**CANDIDATE, "isbn": "9783438052285"},
            {
                **CANDIDATE,
                "isbn": "9783438052285",
                "date": "1977",
                "subjects": [],
                "source_catalog": "LC",
            },
        ]
        queued_scan.save()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        expect(
            page.get_by_text("These 2 may be the same book.")
        ).to_be_visible()
        expect(page.get_by_role("mark")).to_have_text(
            ["year", "1994-2003", "1977"]
        )
        expect(page.get_by_text("Not given: ")).to_have_text(
            ["Not given: page count", "Not given: page count and subjects"]
        )

    def test_two_records_of_an_early_book_are_put_together(
        self, page, live_server, staff_user, queued_scan
    ):
        """A manuscript of 985 is dated as any book is."""
        manuscript = {"title": "Mahzor", "date": "[985]"}
        queued_scan.candidate_records = [
            {**manuscript, "source_catalog": "NLI"},
            {**manuscript, "date": "985.", "source_catalog": "LC"},
        ]
        queued_scan.save()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        expect(
            page.get_by_text("These 2 may be the same book.")
        ).to_be_visible()
        expect(
            page.get_by_text("They agree on every fact they share.")
        ).to_be_visible()


# One book, as two catalogs give it: the first in Hebrew alone, the
# second in both scripts with a number the first does not have.
KUZARI = {
    "title": "ספר הכוזרי",
    "isbn": "9789653010611",
    "authors": [named("הלוי, יהודה")],
    "publishers": [published_by("מוסד הרב קוק", "ירושלים")],
    "date": "1973",
    "source_catalog": "NLI",
}
KUZARI_ELSEWHERE = {
    **KUZARI,
    "title_romanized": "Sefer ha-Kuzari",
    "publishers": [published_by("Mosad ha-Rav Kuk", "Jerusalem")],
    "lccn": "73950123",
    "source_catalog": "LC",
}


@pytest.mark.django_db(transaction=True)
class TestAddingDetailsFromAnotherCatalog:
    """The record chosen describes the book, and another one a person
    ticks fills in what it leaves out."""

    BOX = "Add the romanized title and LCCN from the Library of Congress"

    @pytest.fixture
    def scan(self, queued_scan):
        queued_scan.candidate_records = [KUZARI, KUZARI_ELSEWHERE]
        queued_scan.save()
        return queued_scan

    def _choose_the_first(self, page, live_server):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").first.click()

    def _add_and_open(self, page):
        page.get_by_role("button", name="Add to catalog").click()
        page.get_by_role("status").get_by_role("link").click()
        expect(page.get_by_role("button", name="More")).to_be_visible()

    def test_a_ticked_record_fills_in_what_is_missing(
        self, page, live_server, staff_user, scan
    ):
        self._choose_the_first(page, live_server)
        section = page.get_by_role(
            "region", name="Add details from other catalogs"
        )
        expect(section).to_contain_text("changes nothing already here")
        expect(section).to_contain_text("It agrees with this one")
        box = section.get_by_role("checkbox", name=self.BOX)
        expect(box).not_to_be_checked()
        box.check()
        self._add_and_open(page)

        expect(page.get_by_text("Sefer ha-Kuzari", exact=True)).to_be_visible()
        expect(page.get_by_text("73950123")).to_be_visible()
        expect(page.get_by_text("מוסד הרב קוק")).to_be_visible()
        expect(page.get_by_text("Mosad ha-Rav Kuk")).to_have_count(0)
        expect(page.get_by_role("article")).to_contain_text(
            "Record from the National Library of Israel; romanized title "
            "and LCCN from the Library of Congress"
        )

    def test_one_not_ticked_is_left_out(
        self, page, live_server, staff_user, scan
    ):
        self._choose_the_first(page, live_server)
        self._add_and_open(page)
        expect(page.get_by_text("Sefer ha-Kuzari")).to_have_count(0)
        expect(page.get_by_text("Library of Congress")).to_have_count(0)

    def test_what_it_differs_in_is_named_and_marked(
        self, page, live_server, staff_user, scan
    ):
        scan.candidate_records = [
            KUZARI,
            {**KUZARI_ELSEWHERE, "date": "1980"},
        ]
        scan.save()
        self._choose_the_first(page, live_server)
        expect(
            page.get_by_text("It differs from this one in year")
        ).to_be_visible()
        expect(page.get_by_role("mark")).to_have_text(["1980"])

    def test_the_fuller_record_has_nothing_to_add(
        self, page, live_server, staff_user, scan
    ):
        scan.candidate_records = [KUZARI_ELSEWHERE, KUZARI]
        scan.save()
        self._choose_the_first(page, live_server)
        expect(
            page.get_by_text(
                "The National Library of Israel record adds nothing"
            )
        ).to_be_visible()
        expect(page.get_by_role("checkbox")).to_have_count(0)


@pytest.mark.django_db(transaction=True)
class TestAddingFromTheQueue:
    def test_the_record_is_looked_over_and_added(
        self, page, live_server, staff_user, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").click()

        expect(page.get_by_role("heading", level=1)).to_have_text(
            "Biblia Hebraica Stuttgartensia"
        )
        expect(page.get_by_text("Rudolph, Wilhelm")).to_be_visible()
        expect(page.get_by_text("Bible. Old Testament")).to_be_visible()
        add_new(page, "Shelf", "Study 2")
        page.get_by_label("Notes on this copy").fill("Signed by the editor")
        page.get_by_role("button", name="Add to catalog").click()

        page.wait_for_url("**/ingest/queue/", timeout=10000)
        expect(page.get_by_text("No pending scans")).to_be_visible()
        added = page.get_by_role("status")
        expect(added).to_have_text(
            "Added Biblia Hebraica Stuttgartensia to the catalog."
        )
        added.get_by_role("link").click()
        this_copy = page.get_by_role("complementary", name="This copy")
        expect(this_copy).to_contain_text("Shelf Study 2")
        expect(this_copy).to_contain_text("Signed by the editor")

        record = Record.objects.get(title="Biblia Hebraica Stuttgartensia")
        assert record.subjects.count() == 1
        assert record.authors.count() == 2
        assert "1994" in record.get_date_display()

        queued_scan.refresh_from_db()
        assert queued_scan.status == "confirmed"
        assert queued_scan.created_record == record

    def test_the_way_back_leads_to_the_scan_it_came_from(
        self, page, live_server, staff_user, old_scan, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        use = page.get_by_role("link", name="Use this record")
        page.get_by_text("1 record from the National").nth(1).click()
        use.nth(1).click()
        page.get_by_role("link", name="The records found").click()
        # The one it came from is open, and the newest is not.
        expect(page.get_by_text("ISBN 9780000000099")).to_be_in_viewport()
        expect(use).to_have_count(1)

    def test_a_shelf_used_before_is_one_press(
        self, page, live_server, staff_user, queued_scan
    ):
        shelf = Location.objects.create(label="Study 2")
        Record.objects.create(
            title="Earlier", created_by=staff_user
        ).locations.add(shelf)
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").click()
        page.get_by_role("button", name="Study 2", exact=True).click()
        expect(
            page.get_by_role("button", name="Remove Study 2")
        ).to_be_visible()
        page.get_by_role("button", name="Add to catalog").click()
        expect(page.get_by_role("status")).to_contain_text("Added ")
        added = Record.objects.exclude(title="Earlier").get()
        assert list(added.locations.all()) == [shelf]


@pytest.mark.django_db(transaction=True)
class TestShelvesSetUpInTheAdmin:
    def test_one_with_no_books_is_offered(
        self, page, live_server, staff_user, queued_scan
    ):
        staff_user.is_superuser = True
        staff_user.save()
        login(page, live_server)
        page.goto(f"{live_server.url}/admin/")
        page.get_by_role("link", name="Shelves", exact=True).click()
        page.get_by_role("link", name="Add shelf").first.click()
        page.get_by_label("Name").fill("Study, top shelf")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_text("was added successfully")).to_be_visible()

        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").click()
        box = page.get_by_role("combobox", name="Shelf")
        box.fill("stu")
        expect(
            page.get_by_role("option", name="Study, top shelf", selected=True)
        ).to_be_visible()
        box.press("Enter")
        page.get_by_role("button", name="Add to catalog").click()
        expect(page.get_by_role("status")).to_contain_text("Added ")
        shelf = Record.objects.get().locations.get()
        assert shelf.label == "Study, top shelf"

    def test_one_shelf_written_three_ways_is_made_one(
        self, page, live_server, staff_user, db
    ):
        ensure_fts_table()
        staff_user.is_superuser = True
        staff_user.save()
        names = (
            "Basement bookshelf, right near computer",
            "Basement right bookshelf by computer",
            "Basement bookshelf, right by computer",
        )
        for number, name in enumerate(names):
            book = Record.objects.create(title=f"Book {number}")
            book.locations.add(Location.objects.create(label=name))
            index_record(book)
        left = Location.objects.create(label="Left basement bookshelf")
        book = Record.objects.create(title="Another book")
        book.locations.add(left)
        index_record(book)

        login(page, live_server)
        page.goto(f"{live_server.url}/admin/catalog/location/")
        for name in names:
            page.get_by_role("row", name=name).get_by_role("checkbox").check()
        page.get_by_label("Action:").select_option(
            "Merge selected shelves into one"
        )
        page.get_by_role("button", name="Run").click()

        expect(page.get_by_role("radio")).to_have_count(3)
        page.get_by_role("radio", name=names[2]).check()
        page.get_by_role("button", name="Merge").click()
        expect(
            page.get_by_text(f"“{names[2]}” has 3 records.")
        ).to_be_visible()
        assert set(Location.objects.values_list("label", flat=True)) == {
            names[2],
            left.label,
        }

        page.goto(f"{live_server.url}/search/")
        filters = page.get_by_role("complementary", name="Filters")
        expect(filters.get_by_role("link")).to_have_text(
            [re.compile(names[2] + r"\s+3"), re.compile(left.label + r"\s+1")]
        )


@pytest.mark.django_db(transaction=True)
class TestAlreadyInTheCatalog:
    """Adding a book the catalog already has says so, and still lets a
    second copy in."""

    @pytest.fixture
    def held(self, db):
        ensure_fts_table()
        record = Record.objects.create(title="Biblia Hebraica, first copy")
        record.external_identifiers.create(
            identifier_type="LCCN", value=CANDIDATE["lccn"]
        )
        record.locations.add(Location.objects.create(label="Study 2"))
        return record

    def test_the_card_leads_to_the_copy_already_here(
        self, page, live_server, staff_user, held, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        card = page.get_by_role(
            "article", name="from the National Library of Israel"
        )
        expect(card).to_contain_text("Already in the catalog")
        expect(card).to_contain_text("on Study 2")
        card.get_by_role("link", name="Biblia Hebraica, first copy").click()
        expect(
            page.get_by_role("heading", name="Biblia Hebraica, first copy")
        ).to_be_visible()

    def test_another_copy_can_be_added(
        self, page, live_server, staff_user, held, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").click()
        expect(page.get_by_text("Already in the catalog")).to_be_visible()
        expect(
            page.get_by_role("link", name="Biblia Hebraica, first copy")
        ).to_be_visible()

        expect(
            page.get_by_text("This makes a record for another copy.")
        ).to_be_visible()
        page.get_by_role("button", name="Add to catalog").click()
        expect(page.get_by_role("status")).to_contain_text("Added ")
        assert Record.objects.count() == 2

    def test_an_oclc_number_with_a_prefix_finds_the_copy_here(
        self, page, live_server, staff_user, queued_scan
    ):
        """One catalog writes (OCoLC)on1291697920 and another
        1291697920, and both are WorldCat's 1291697920."""
        ensure_fts_table()
        here = Record.objects.create(title="Biblia Hebraica, from LC")
        here.external_identifiers.create(
            identifier_type="OCLC", value="1291697920"
        )
        queued_scan.candidate_records = [
            {
                **parse_record(
                    marc_record(
                        ("245", "$aBiblia Hebraica."),
                        ("035", "$a(OCoLC)on1291697920"),
                    )
                ),
                "source_catalog": "NLI",
            }
        ]
        queued_scan.save()
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        card = page.get_by_role(
            "article", name="from the National Library of Israel"
        )
        expect(card).to_contain_text("Already in the catalog")
        expect(card).to_contain_text("OCLC 1291697920")
        expect(card).not_to_contain_text("on1291697920")

    def test_a_book_not_here_has_no_notice(
        self, page, live_server, staff_user, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").click()
        expect(
            page.get_by_role("button", name="Add to catalog")
        ).to_be_visible()
        expect(page.get_by_text("Already in the catalog")).to_have_count(0)


@pytest.mark.django_db(transaction=True)
class TestAScanThatMovedOn:
    """A page left open shows a scan as it was."""

    def test_adding_from_a_second_tab_leads_to_the_record_already_made(
        self, page, live_server, staff_user, queued_scan
    ):
        login(page, live_server)
        other = page.context.new_page()
        for tab in (page, other):
            tab.goto(f"{live_server.url}/ingest/queue/")
            tab.get_by_role("link", name="Use this record").click()
        for tab in (page, other):
            tab.get_by_role("button", name="Add to catalog").click()
            expect(tab.get_by_role("status")).to_contain_text(
                "Added Biblia Hebraica Stuttgartensia"
            )
        assert Record.objects.count() == 1

    def test_a_scan_searched_again_does_not_add_another_book(
        self, page, live_server, staff_user, queued_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        page.get_by_role("link", name="Use this record").click()
        queued_scan.candidate_records = [{**CANDIDATE, "title": "Other"}]
        queued_scan.save()

        page.get_by_role("button", name="Add to catalog").click()
        expect(page.get_by_role("heading", name="Not added")).to_be_visible()
        assert not Record.objects.exists()
        page.get_by_role("link", name="Back to the queue").click()
        expect(
            page.get_by_role("article", name="Other, from the")
        ).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestZeroCandidateScan:
    def test_says_so_and_what_can_be_done(
        self, page, live_server, staff_user, empty_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        row = _row(page, empty_scan)
        expect(row).to_contain_text("No records found")
        expect(row.get_by_role("button", name="Search again")).to_be_visible()
        expect(
            row.get_by_role("link", name="enter the book by hand")
        ).to_be_visible()
        expect(row.get_by_role("button", name="Discard")).to_be_visible()

    @patch("ingest.views.isbn_lookup")
    def test_search_again_fills_the_row_with_what_it_finds(
        self, mock_lookup, page, live_server, staff_user, empty_scan
    ):
        mock_lookup.return_value = answers(
            {
                "NLI": [dict(CANDIDATE)],
                "LC": [],
            }
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        page.get_by_role("button", name="Search again").click()

        expect(
            page.get_by_role("link", name="Use this record")
        ).to_be_visible()
        expect(page.get_by_text("No records found")).to_have_count(0)

        empty_scan.refresh_from_db()
        assert len(empty_scan.candidate_records) == 1


@pytest.mark.django_db(transaction=True)
class TestQueueVisibilityAcrossUsers:
    """Several people scan while one reviews; that only works if every
    logged-in cataloger sees the whole queue, not just their own scans.
    """

    def test_a_different_cataloger_sees_and_can_discard_the_scan(
        self, page, live_server, staff_user, queued_scan
    ):
        User.objects.create_user(username="cataloger2", password="testpass123")
        login(page, live_server, username="cataloger2", password="testpass123")
        page.goto(f"{live_server.url}/ingest/queue/")

        expect(_row(page, queued_scan)).to_be_visible()

        page.get_by_role("button", name="Discard").click()
        page.wait_for_url("**/ingest/queue/", timeout=10000)
        expect(page.get_by_text("No pending scans")).to_be_visible()

        queued_scan.refresh_from_db()
        assert queued_scan.status == "discarded"


@pytest.mark.django_db(transaction=True)
class TestDiscardRetention:
    def test_discard_says_when_the_scan_is_deleted(
        self, page, live_server, staff_user, queued_scan, settings
    ):
        """The period comes from the setting the sweep reads, and the
        button carries it, so a screen reader gives it with the button.
        """
        settings.STAGING_RETENTION_DAYS = 12
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        discard = page.get_by_role("button", name="Discard", exact=True)
        expect(discard).to_have_accessible_description(
            re.compile(r"photograph are deleted 12 days later")
        )
        expect(
            page.get_by_text("photograph are deleted 12 days later")
        ).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestLongPendingScans:
    """A scan nobody finishes stays in the queue forever by design --
    the badge and filter are what tell "kept forever" apart from "kept
    and forgotten."
    """

    def test_the_queue_distinguishes_recent_from_old(
        self, page, live_server, staff_user, queued_scan, old_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        badge = page.get_by_text("Long pending", exact=True)
        rows = page.get_by_role("article", name=HEADINGS[old_scan.isbn])
        expect(badge).to_have_count(1)
        expect(
            rows.filter(has_text=old_scan.isbn).filter(has=badge)
        ).to_have_count(1)

    def test_a_recent_only_queue_offers_no_filter(
        self, page, live_server, staff_user, queued_scan
    ):
        """Not a default filter: with nothing old to find, the queue
        does not offer to narrow itself."""
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        expect(page.get_by_role("link", name="long-pending")).to_have_count(0)

    def test_filtering_shows_only_the_old_ones(
        self, page, live_server, staff_user, queued_scan, old_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")

        page.get_by_role("link", name="long-pending").click()
        page.wait_for_url("**/ingest/queue/?age=old", timeout=10000)

        old = page.get_by_text(f"ISBN {old_scan.isbn}")
        recent = page.get_by_text(f"ISBN {queued_scan.isbn}")
        expect(old).to_be_visible()
        expect(recent).to_have_count(0)

        # Old scans stay visible without asking -- this is a filter a
        # cataloger reaches for, not one applied on their behalf.
        page.get_by_role("link", name="Show all pending scans").click()
        expect(recent).to_be_visible()
        expect(old).to_be_visible()

    def test_discarding_from_the_filtered_view_removes_the_scan(
        self, page, live_server, staff_user, old_scan
    ):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/?age=old")

        page.get_by_role("button", name="Discard").click()

        page.wait_for_url("**/ingest/queue/?age=old", timeout=10000)
        expect(page.get_by_text("No long-pending scans")).to_be_visible()

        old_scan.refresh_from_db()
        assert old_scan.status == "discarded"


@pytest.mark.django_db(transaction=True)
class TestQueueControlsStayInViewport:
    """The badge and the filter link are exactly the kind of addition
    that pushes the narrowest phones still in use into sideways
    scrolling; see TestNothingScrollsSideways in test_site_chrome.py
    for the same check on the pages it covers.

    Logged in as a plain cataloger rather than ``staff_user``: the
    header's Admin link is a separate, pre-existing overflow at 320px
    that has nothing to do with the queue, and mixing it in here would
    make this test fail for a reason this change did not cause.
    """

    @pytest.mark.parametrize("width", [320, 360, 375, 414])
    def test_the_queue_stays_inside_the_viewport(
        self, page, live_server, queued_scan, old_scan, width
    ):
        User.objects.create_user(username="cataloger", password="testpass123")
        login(page, live_server, username="cataloger", password="testpass123")
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(f"{live_server.url}/ingest/queue/")

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth"
            " - document.documentElement.clientWidth"
        )
        assert overflow <= 0, (
            f"{width}px: page scrolls sideways by {overflow}px"
        )
