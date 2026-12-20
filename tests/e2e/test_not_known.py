"""End-to-end tests: what a person sees of a catalog record whose place or
publisher is not known, or is written in half of a pair of brackets, or
whose language is not coded.
"""

import pytest
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from sources.marc import parse_record
from tests.candidates import marc_record
from tests.e2e.conftest import login

# The fields as the Library of Congress, the National Library of Israel
# and the Deutsche Nationalbibliothek send them.
NOT_KNOWN = (
    ("008", "840120s1980    xx            000 0 |||  "),
    ("245", "$aHistoria del pueblo judío"),
    ("260", "$a[S.l. :$bs.n.],$c1980$e(Bogotá :$fColombia Nueva)"),
    ("490 0", "$a#$v296"),
)
IN_HEBREW = (
    ("245", "$aשירים ליום טוב"),
    ("264 1", "$a[ישראל] :$b[מוציא לאור לא ידוע],$c2022."),
)
IN_PARENTHESES = (
    ("245", "$aסקר הזקנים"),
    ("260", "$a(ירושלים :$bהמוסד לביטוח לאומי),$c[1980]."),
)
WITH_A_PERIOD = (
    ("008", "170412s[1995?]    gw ||||| |||| 00||||ger  "),
    ("041", "$ager"),
    ("245", "$aObstbau im Wandel"),
    ("264 1", "$aWeihenstephan$b[o.V.]$c1995"),
    ("650 7", "$aObstbau$2gnd"),
    ("650 7", "$a:z Geschichte 1985-1995$2gnd"),
)


def add_from_queue(page, live_server, staff_user, *records):
    """Confirm each of *records* in the review queue, one scan apiece."""
    ensure_fts_table()
    for fields in records:
        ScanResult.objects.create(
            scan_type="isbn",
            isbn="9780805200751",
            candidate_records=[parse_record(marc_record(*fields))],
            scanned_by=staff_user,
        )
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/queue/")
    details = page.get_by_role("button", name="Details")
    for left in range(len(records) - 1, -1, -1):
        details.first.click()
        page.get_by_role("button", name="Confirm").click()
        expect(details).to_have_count(left)


@pytest.mark.django_db(transaction=True)
class TestNotKnown:
    def entries(self, page, live_server, key, label):
        """The entries of one browse list."""
        page.goto(f"{live_server.url}/browse/{key}/")
        expect(page.get_by_role("heading", level=1)).to_have_text(label)
        return page.get_by_role("list", name=label, exact=True).get_by_role(
            "link"
        )

    def test_the_browse_lists_hold_names_only(
        self, page, live_server, staff_user
    ):
        add_from_queue(
            page,
            live_server,
            staff_user,
            NOT_KNOWN,
            IN_HEBREW,
            IN_PARENTHESES,
            WITH_A_PERIOD,
        )
        for key, label, headings in (
            ("publishers", "Publishers", ["המוסד לביטוח לאומי"]),
            ("places", "Places", ["Weihenstephan", "[ישראל]", "ירושלים"]),
            ("subjects", "Subjects", ["Obstbau"]),
        ):
            entries = self.entries(page, live_server, key, label)
            expect(entries).to_have_count(len(headings))
            for heading in headings:
                expect(
                    entries.filter(has=page.get_by_text(heading, exact=True))
                ).to_have_count(1)

        page.goto(f"{live_server.url}/browse/series/")
        expect(
            page.get_by_text("The catalog has no series yet.")
        ).to_be_visible()

    @pytest.mark.parametrize(
        "fields, statement",
        [
            (NOT_KNOWN, "[S.l. : s.n.], 1980"),
            (IN_HEBREW, "[ישראל] : [מוציא לאור לא ידוע], 2022"),
        ],
        ids=["latin", "hebrew"],
    )
    def test_the_record_page_gives_the_catalogs_own_statement(
        self, page, live_server, staff_user, fields, statement
    ):
        add_from_queue(page, live_server, staff_user, fields)
        record = Record.objects.get()
        page.goto(f"{live_server.url}/catalog/{record.record_id}/")
        expect(
            page.get_by_role("article").get_by_text(statement, exact=True)
        ).to_be_visible()

    def test_a_language_that_is_not_coded_is_not_named(
        self, page, live_server, staff_user
    ):
        add_from_queue(page, live_server, staff_user, NOT_KNOWN)
        record = Record.objects.get()
        page.goto(f"{live_server.url}/catalog/{record.record_id}/")
        expect(
            page.get_by_role("definition").filter(has_text="1980")
        ).to_have_text("[S.l. : s.n.], 1980 1980.")

    def test_a_language_coded_in_041_is_named(
        self, page, live_server, staff_user
    ):
        add_from_queue(page, live_server, staff_user, WITH_A_PERIOD)
        record = Record.objects.get()
        page.goto(f"{live_server.url}/catalog/{record.record_id}/")
        expect(
            page.get_by_role("definition").filter(has_text="1995")
        ).to_contain_text("In German.")

    def test_the_edit_form_leaves_the_publisher_to_be_filled(
        self, page, live_server, staff_user
    ):
        add_from_queue(page, live_server, staff_user, NOT_KNOWN)
        record = Record.objects.get()
        page.goto(f"{live_server.url}/ingest/edit/{record.record_id}/")
        expect(page.get_by_label("Place of publication")).to_have_value("")
        expect(page.get_by_label("Publication statement")).to_have_value(
            "[S.l. : s.n.], 1980"
        )
        expect(page.get_by_role("button", name="Remove s.n.")).to_have_count(0)
