"""A catalog's record with no title statement (245) is not offered to be
added: it would make a record with no title."""

import re
from pathlib import Path
from unittest.mock import Mock

from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from sources.sru import SRUResult
from tests.e2e.conftest import login

ISBN = "9780452265332"
NOTHING = SRUResult(
    success=True,
    data=(
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
        "<numberOfRecords>0</numberOfRecords></searchRetrieveResponse>"
    ),
)
WITHOUT_A_TITLE = SRUResult(
    success=True,
    data=re.sub(
        r'<datafield tag="245".*?</datafield>',
        "",
        (
            Path(__file__).parents[1]
            / "fixtures"
            / "sru"
            / "new_ideas_k10plus.xml"
        ).read_text(),
        flags=re.DOTALL,
    ),
)


def test_a_record_with_no_title_is_not_offered(
    page, live_server, staff_user, monkeypatch
):
    monkeypatch.setattr(
        "sources.cascade.client_for",
        lambda catalog: Mock(
            search=Mock(
                return_value=(
                    WITHOUT_A_TITLE if catalog.code == "NLI" else NOTHING
                )
            )
        ),
    )
    ensure_fts_table()
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    page.get_by_label("ISBN").fill(ISBN)
    page.get_by_role("button", name="Look up").click()

    expect(
        page.get_by_role("heading", name=f"No records for ISBN {ISBN}")
    ).to_be_visible(timeout=10000)
    expect(page.get_by_role("link", name="Use this record")).to_have_count(0)
    expect(page.get_by_text("[No title]")).to_have_count(0)
