"""Reading an ISBN barcode with the camera, through a fake camera that
shows a barcode."""

from unittest.mock import patch

import pytest
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from tests.candidates import answers
from tests.e2e.barcodes import write_barcode_video
from tests.e2e.conftest import login
from tests.e2e.test_ingest import MOCK_ISBN_RESULT

ISBN = "9780140449136"


@pytest.fixture
def camera_page(playwright, tmp_path):
    """A page in a browser whose camera shows the barcode for ISBN."""
    video = tmp_path / "barcode.y4m"
    write_barcode_video(video, ISBN)
    browser = playwright.chromium.launch(
        args=[
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-video-capture={video}",
        ]
    )
    yield browser.new_context().new_page()
    browser.close()


@patch("ingest.views.isbn_lookup")
def test_the_camera_reads_a_barcode_and_looks_it_up(
    mock_lookup, camera_page, live_server, staff_user
):
    """Inside the guide box, a barcode is read, put in the ISBN field and
    looked up, with nothing fetched from another site."""
    mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
    ensure_fts_table()
    page = camera_page
    elsewhere = []
    page.on(
        "request",
        lambda request: (
            None
            if request.url.startswith(live_server.url)
            else elsewhere.append(request.url)
        ),
    )
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    page.get_by_role("button", name="Scan with the camera").click()

    expect(page.get_by_label("ISBN")).to_have_value(ISBN, timeout=15000)
    expect(
        page.get_by_text("The social life of information").first
    ).to_be_visible(timeout=10000)
    assert mock_lookup.call_args.args == (ISBN,)
    expect(
        page.get_by_role("button", name="Scan with the camera")
    ).to_be_visible()
    assert elsewhere == []
