"""The Queue badges keep up with the queue while a page stays open."""

from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from tests.e2e.conftest import login
from tests.scans import scan_with


def test_the_badges_follow_scans_without_a_reload(
    page, live_server, staff_user
):
    """A scan sent from a phone raises every Queue badge, and one dealt
    with elsewhere lowers it, while the page stays as it was loaded."""
    ensure_fts_table()
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")
    page.evaluate("window.loadedOnce = true")

    header = page.get_by_role("navigation", name="Main")
    tabs = page.get_by_role("navigation", name="Ingest method")
    expect(
        header.get_by_role("link", name="Queue", exact=True)
    ).to_be_visible()
    expect(tabs.get_by_role("link", name="Queue 0")).to_be_visible()

    scan = scan_with(
        {"title": "The social life of information"}, scanned_by=staff_user
    )

    expect(header.get_by_role("link", name="Queue, 1 waiting")).to_be_visible(
        timeout=10000
    )
    expect(tabs.get_by_role("link", name="Queue 1")).to_be_visible()

    scan.status = "confirmed"
    scan.save()

    expect(header.get_by_role("link", name="Queue", exact=True)).to_be_visible(
        timeout=10000
    )
    expect(tabs.get_by_role("link", name="Queue 0")).to_be_visible()
    assert page.evaluate("window.loadedOnce") is True


def test_the_phone_bar_badge_follows_too(page, live_server, staff_user):
    """On a phone the badge sits on the navigation bar's Queue icon."""
    ensure_fts_table()
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    bar = page.get_by_role("navigation", name="Main")
    expect(bar.get_by_role("link", name="Queue", exact=True)).to_be_visible()

    scan_with(
        {"title": "The social life of information"}, scanned_by=staff_user
    )

    expect(bar.get_by_role("link", name="Queue, 1 waiting")).to_be_visible(
        timeout=10000
    )
