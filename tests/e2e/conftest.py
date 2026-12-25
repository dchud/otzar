"""Shared fixtures for end-to-end Playwright tests."""

import math
import os
import re
import threading

os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from catalog.models import (
    Author,
    ExternalIdentifier,
    Location,
    Publisher,
    Record,
    Subject,
)
from catalog.search import ensure_fts_table, index_record

# The suite blocks sockets, and the live-server fixture these tests run
# against needs a real one on the loopback interface. Allowing the two
# loopback addresses keeps that working while an outbound call from the
# Python side still fails, which is the reason the block exists.
#
# It does not constrain the browser. Playwright drives it in a separate
# process, so a page that fetches an off-origin asset is invisible here;
# test_asset_delivery.py covers that by aborting off-origin requests
# through the browser context and asserting none were attempted.
_LOOPBACK = ["127.0.0.1", "::1"]


def pytest_collection_modifyitems(items):
    for item in items:
        item.add_marker(pytest.mark.allow_hosts(_LOOPBACK))


# Hands each Content-Security-Policy violation on a page to Python. An
# init script runs before anything on the page does, so a violation
# while the page is still being parsed is caught too.
_REPORT_POLICY_VIOLATIONS = """
document.addEventListener("securitypolicyviolation", (event) => {
  window.reportPolicyViolation({
    page: location.pathname,
    directive: event.effectiveDirective,
    blocked: event.blockedURI,
    source: event.sourceFile + ":" + event.lineNumber,
    sample: event.sample,
  });
});
"""


def watch_policy_violations(context):
    """The Content-Security-Policy violations on the pages of *context*,
    as a list that fills while the pages run.

    Playwright passes a page's calls to Python only while a Playwright
    call is running, so make one before reading the list."""
    violations = []

    def report(violation):
        violations.append(violation)

    context.expose_function("reportPolicyViolation", report)
    context.add_init_script(_REPORT_POLICY_VIOLATIONS)
    return violations


@pytest.fixture
def context(context):
    """A browser context whose pages fail the test on anything the
    Content-Security-Policy refuses: a page that works only once the
    policy is loosened is a page the policy breaks.

    The list is ``context.policy_violations``, for a test that checks it
    itself; a test that causes a violation on purpose empties it."""
    context.policy_violations = watch_policy_violations(context)
    yield context
    context.cookies()
    assert context.policy_violations == [], (
        f"the Content-Security-Policy refused: {context.policy_violations}"
    )


# Upper bound on how long a stand-in held by ``Steps`` waits to be let
# go on. Only a test that never gets to letting it go reaches it; it
# exists so that such a test fails instead of holding a server thread
# forever.
RELEASE_TIMEOUT = 30


class Steps:
    """Holds a stand-in for a slow service at each of its steps until the
    test lets it go on.

    A sleep in the stand-in gives each state it reports a fixed time on
    screen, and a page that asks for the state on a timer can miss it on
    a loaded machine. Held instead, a state stays until the test has
    seen it: the stand-in calls ``hold()`` after reporting it, and the
    test calls ``release()`` once its assertions about it pass.

    The stand-in runs on a server thread and the test on its own, so the
    two calls can come in either order: a release that comes first lets
    the next hold pass at once.
    """

    def __init__(self):
        self._turn = threading.Condition()
        self._released = 0

    def hold(self):
        """Wait here until the test lets the stand-in go on."""
        with self._turn:
            if not self._turn.wait_for(
                lambda: self._released > 0, timeout=RELEASE_TIMEOUT
            ):
                raise AssertionError("the stand-in was never let go on")
            self._released -= 1

    def release(self, times=1):
        """Let the stand-in past its next hold, or its next *times*."""
        with self._turn:
            self._released += times
            self._turn.notify_all()

    def release_all(self):
        """Let the stand-in past every hold from here on."""
        with self._turn:
            self._released = math.inf
            self._turn.notify_all()


@pytest.fixture
def steps():
    """A ``Steps`` that lets its stand-in go on when the test ends, so
    that a test that fails part way does not leave a request waiting."""
    held = Steps()
    yield held
    held.release_all()


def htmx_idle(page: Page, element_id):
    """Wait until htmx is done with the element *element_id*: no request
    of its own still out, and nothing being swapped into it.

    htmx marks an element ``htmx-request`` while its request is out, and
    takes the mark off once the answer is swapped in and before the
    ``htmx:afterRequest`` handlers run, in one go. It then marks the
    target ``htmx-settling`` for the settle delay (20 ms), and only after
    that are the handlers of what was swapped in attached.
    """
    page.wait_for_function(
        "(id) => {"
        " const classes = document.getElementById(id).classList;"
        " return !['htmx-request', 'htmx-swapping', 'htmx-settling']"
        ".some((name) => classes.contains(name));"
        " }",
        arg=element_id,
    )


def poll_answered(page: Page, url, element_id):
    """Wait for the next answer to the poll at *url*, and for the page to
    have done what it says to the element *element_id*.

    Whatever a poll could change, it has had its chance once this
    returns, so an assertion that it changed nothing means something.
    """
    with page.expect_response(url) as answer:
        pass
    answer.value.finished()
    htmx_idle(page, element_id)


TITLE_PAGE_POLL = "**/ingest/scan-title/poll/**"


def pin_poll(page: Page):
    """Stop the poll on the title page screen from swapping its list of
    photos out.

    The poll replaces the whole list every few seconds, button and all,
    and htmx drops a request whose element is no longer in the document.
    A click that lands in the middle of a tick therefore does nothing at
    all, silently -- which on a loaded runner is often enough. Serving
    the poll a 204 leaves the DOM alone, so a button the test needs to
    press stays the element it resolved.

    Only pin the poll on a device whose list is not what the test is
    checking, or lift the pin with ``unpin_poll`` once the click is
    sent. Call it once the photos the test needs are on screen; it waits
    out a tick already in flight, settle and all, before it returns.
    """
    page.route(
        TITLE_PAGE_POLL, lambda route: route.fulfill(status=204, body="")
    )
    htmx_idle(page, "title-page-results")


def unpin_poll(page: Page):
    """Let the title page screen's poll swap its list again."""
    page.unroute(TITLE_PAGE_POLL)


@pytest.fixture
def staff_user(db):
    return User.objects.create_user(
        username="testadmin", password="testpass123", is_staff=True
    )


@pytest.fixture
def sample_record(db, staff_user):
    """Create a sample record with related data for browsing/viewing tests."""
    ensure_fts_table()

    author = Author.objects.create(
        name="Brown, John Seely", name_romanized="Brown, John Seely"
    )
    author2 = Author.objects.create(name="Duguid, Paul")
    publisher = Publisher.objects.create(
        name="Harvard Business School Press", place="Boston"
    )
    subject = Subject.objects.create(
        heading="Information society", source="LC"
    )
    subject2 = Subject.objects.create(
        heading="Information technology", source="LC"
    )
    location = Location.objects.create(label="Floor 1, Shelf A")

    record = Record.objects.create(
        title="The social life of information",
        date_of_publication=2000,
        place_of_publication="Boston",
        language="eng",
        source_catalog="LC",
        created_by=staff_user,
    )
    # One at a time, which is the order the record names them in.
    record.authors.add(author)
    record.authors.add(author2)
    record.publishers.add(publisher)
    record.subjects.add(subject, subject2)
    record.locations.add(location)
    ExternalIdentifier.objects.create(
        record=record, identifier_type="ISBN", value="0875847625"
    )
    ExternalIdentifier.objects.create(
        record=record, identifier_type="LCCN", value="99049068"
    )

    index_record(record)
    return record


@pytest.fixture
def german_record(db, staff_user):
    """A record whose language code diverges between ISO 639-2/B and 639-3.

    MARC 008/35-37 says ``ger`` for German, and pycountry finds that only
    under ``bibliographic``, so a lookup that reaches for ``alpha_3``
    alone renders the field blank.
    """
    ensure_fts_table()

    record = Record.objects.create(
        title="Der Zauberberg",
        date_of_publication=1924,
        place_of_publication="Berlin",
        language="ger",
        created_by=staff_user,
    )
    index_record(record)
    return record


def login(
    page: Page, live_server, username="testadmin", password="testpass123"
):
    """Log in via the login page."""
    page.goto(f"{live_server.url}/accounts/login/")
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Log in").click()
    page.wait_for_url(f"{live_server.url}/")


def search_results(page: Page):
    """The list of results on a catalog page, named by the heading over
    it: how many results a search found, or "Catalog" with nothing
    typed. A wide screen shows the picked record's title again in the
    preview beside the list, so a result is looked for inside it."""
    return page.get_by_role("main").get_by_role(
        "list", name=re.compile(r"results? for|^Catalog$")
    )


def open_account_menu(page: Page):
    """Open the header's account menu: Change password, Admin, Log out."""
    page.get_by_role("button", name="Account").click()


def log_out(page: Page):
    """Log out through the account menu."""
    open_account_menu(page)
    page.get_by_role("button", name="Log out").click()


def add_from_queue(page, live_server):
    """Add the first record of the scan that is open in the queue, and
    wait for the queue to say so."""
    page.goto(f"{live_server.url}/ingest/queue/")
    page.get_by_role("link", name="Use this record").first.click()
    page.get_by_role("button", name="Add to catalog").click()
    expect(page.get_by_role("status")).to_contain_text("Added ")


def choose(page, label, name, typed=None):
    """Choose *name* in one of the record form's pickers, by typing it."""
    page.get_by_role("combobox", name=label, exact=True).fill(typed or name)
    page.get_by_role("option", name=name).first.click()


def add_new(page, label, name):
    """Add *name* in one of the pickers as something the catalog lacks."""
    choose(page, label, f"Add “{name}” as a new", typed=name)
