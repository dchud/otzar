"""End-to-end tests: names, subjects and publishers as a catalog gives
them, in full, from the queue to the record and back by search.
"""

import pytest
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from sources.marc import parse_record
from tests.candidates import marc_record
from tests.e2e.conftest import login, search_results
from tests.scans import confirm_url, scan_with

NAMES = (
    "Menaḥem Mendel, of Kotsk, 1787-1859",
    "Universiṭah ha-ʻIvrit bi-Yerushalayim. Makhon le-madaʻe ha-Yahadut",
    "World Congress of Jewish Studies (12th : 1997 : Jerusalem)",
)
SUBJECTS = (
    "Hasidim",
    "Maimonides, Moses, 1135-1204. Moreh nevukhim -- Commentaries",
    "Bible. Pentateuch -- Commentaries",
    "Kock (Poland) -- History",
)

MARC = (
    ("100", "$aMenaḥem Mendel,$cof Kotsk,$d1787-1859,$eauthor."),
    ("245", "$aEmet ṿe-emunah"),
    ("264 4", "$c©1998"),
    ("264 1", "$aYerushalayim :$bMosad Byaliḳ :$bMagnes,$c1997."),
    ("650", "$aHasidim."),
    ("600", "$aMaimonides, Moses,$d1135-1204.$tMoreh nevukhim$vCommentaries."),
    ("630", "$aBible.$pPentateuch$vCommentaries."),
    ("651", "$aKock (Poland)$xHistory."),
    ("700", "$6880-01$aLevin, Anat,$eeditor."),
    (
        "710",
        "$aUniversiṭah ha-ʻIvrit bi-Yerushalayim.$bMakhon le-madaʻe ha-Yahadut.",
    ),
    (
        "711",
        "$aWorld Congress of Jewish Studies$n(12th :$d1997 :$cJerusalem)",
    ),
    ("710", "$aMagnes,$epublisher."),
    ("880", "$6700-01/(2/r$aלוין, ענת."),
)


@pytest.fixture
def scan(db, staff_user):
    ensure_fts_table()
    return scan_with(parse_record(marc_record(*MARC)), scanned_by=staff_user)


@pytest.mark.django_db(transaction=True)
class TestHeadingsInFull:
    def test_the_queue_shows_them(self, page, live_server, scan):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/queue/")
        expect(page.get_by_role("row", name="Emet ṿe-emunah")).to_contain_text(
            "+3"
        )
        page.get_by_role("button", name="Details").click()
        people = page.get_by_role("definition").filter(has_text="Kotsk")
        for text in (*NAMES, "Levin, Anat (editor)"):
            expect(people).to_contain_text(text)
        publishers = page.get_by_role("definition").filter(has_text="Magnes")
        expect(publishers).to_have_text("Mosad Byaliḳ; Magnes")

    def test_they_reach_the_record_and_lead_back_to_it(
        self, page, live_server, scan
    ):
        login(page, live_server)
        page.goto(live_server.url + confirm_url(scan))
        for text in (*NAMES, *SUBJECTS, "Mosad Byaliḳ", "Magnes"):
            expect(page.get_by_text(text)).to_be_visible()
        page.get_by_role("button", name="Add to catalog").click()

        article = page.get_by_role("article")
        for text in (*NAMES, *SUBJECTS, "לוין, ענת"):
            expect(article.get_by_role("link", name=text)).to_be_visible()
        expect(article).to_contain_text(
            "Yerushalayim : Mosad Byaliḳ : Magnes, 1997."
        )

        # A name this long still fits a phone when it is a filter.
        page.set_viewport_size({"width": 390, "height": 844})
        article.get_by_role("link", name=NAMES[1]).click()
        expect(
            page.get_by_role("link", name=f"Remove filter: Author, {NAMES[1]}")
        ).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") == 390

        # By the name in either script, and by the body it came out of.
        for typed in ("לוין", "Levin", "World Congress"):
            page.goto(f"{live_server.url}/?q={typed}")
            expect(
                search_results(page).get_by_role(
                    "heading", name="Emet ṿe-emunah"
                )
            ).to_be_visible()
