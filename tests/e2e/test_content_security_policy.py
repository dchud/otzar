"""Every kind of page works under the Content-Security-Policy.

The policy refuses whatever a page does not name: an inline script, a
style attribute, a script or an image from another site, a WebAssembly
module the policy does not allow. A page that needs one breaks
quietly, with nothing on the screen but an event on the page, so these
tests visit each kind of page and do what loads the rest of it -- a
search, a preview, a lookup, a photograph, the camera -- and fail on
any violation. The ``context`` fixture in conftest.py does the failing
for a test's own page; the camera has a browser of its own and is
checked here.

The admin is visited model by model, from the admin's registry, with
each model's actions run as far as the page that asks to confirm.
"""

import re
from unittest.mock import patch

import pytest
from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django.apps import apps
from django.conf import settings as django_settings
from django.contrib import admin
from django.contrib.admin import AdminSite as DjangoAdminSite
from django.contrib.auth.models import Group, User
from django.test import Client, RequestFactory
from django.urls import URLPattern, reverse
from playwright.sync_api import expect

from catalog.models import (
    Author,
    Location,
    Publisher,
    Record,
    Series,
    SpellingGroup,
    Subject,
)
from catalog.search import ensure_fts_table, index_record
from ingest.models import APIUsageLog, ScanResult
from sources.cascade import CascadeResult
from tests.candidates import answers
from tests.e2e.conftest import (
    add_from_queue,
    choose,
    login,
    open_account_menu,
    search_results,
    watch_policy_violations,
)
from tests.e2e.test_ingest import MOCK_ISBN_RESULT
from tests.e2e.test_series_kind import TALMUD_CANDIDATE
from tests.e2e.test_title_page_handoff import (
    FIXTURE_IMAGE,
    SAMPLE_OCR_RESPONSE,
    SAMPLE_USAGE,
    WIDE_CANDIDATES,
)
from tests.phones import phone_path

WIDE = {"width": 1280, "height": 900}


def _found_on_title_search(_metadata, progress=None, again=False):
    return {"NLI": CascadeResult(records=WIDE_CANDIDATES[:2])}


@pytest.fixture
def talmud_scan(db, staff_user):
    """A scan whose record is a volume of a set."""
    ensure_fts_table()
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9781422617893",
        candidate_records=[TALMUD_CANDIDATE],
        scanned_by=staff_user,
    )


@pytest.mark.django_db(transaction=True)
class TestThePolicy:
    def test_every_page_is_sent_it_and_it_is_enforced(self, page, live_server):
        response = page.goto(live_server.url)

        assert (
            "default-src 'self'" in response.headers["content-security-policy"]
        )
        assert "content-security-policy-report-only" not in response.headers
        assert response.headers["permissions-policy"].startswith(
            "camera=(self)"
        )

    def test_an_inline_script_is_refused_and_reported(self, page, live_server):
        """What the other tests rely on: a script the policy does not
        name does not run, and the refusal reaches the test."""
        page.goto(live_server.url)

        refused = page.evaluate(
            """() => new Promise((resolve) => {
              document.addEventListener(
                "securitypolicyviolation",
                (event) => resolve(event.effectiveDirective),
                { once: true },
              );
              const script = document.createElement("script");
              script.textContent = "window.ranInline = true;";
              document.body.append(script);
            })"""
        )

        assert refused == "script-src-elem"
        assert page.evaluate("window.ranInline") is None
        page.evaluate("0")
        assert [v["directive"] for v in page.context.policy_violations] == [
            "script-src-elem"
        ]
        page.context.policy_violations.clear()


@pytest.mark.django_db(transaction=True)
class TestCatalogPages:
    def test_the_catalog_a_search_and_a_record(
        self, page, live_server, sample_record, german_record
    ):
        page.set_viewport_size(WIDE)
        login(page, live_server)
        expect(search_results(page)).to_be_visible()

        page.goto(f"{live_server.url}/search/?q=information")
        results = search_results(page)
        results.get_by_role("link", name="The social life").first.click()
        preview = page.get_by_role("complementary", name="Preview")
        preview.get_by_role("link", name="Open record").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "The social life of information"
        )
        page.get_by_role("button", name="More").click()
        expect(
            page.get_by_role("link", name="Open in the admin")
        ).to_be_visible()
        open_account_menu(page)
        expect(
            page.get_by_role("link", name="Change password")
        ).to_be_visible()

    def test_browse_lists_a_set_and_its_volumes(
        self, page, live_server, staff_user, talmud_scan
    ):
        page.set_viewport_size(WIDE)
        login(page, live_server)
        add_from_queue(page, live_server)

        page.goto(f"{live_server.url}/browse/authors/")
        page.goto(f"{live_server.url}/browse/titles/")
        preview = page.get_by_role("complementary", name="Preview")
        expect(preview.get_by_role("heading")).to_have_text("Pesahim")

        page.goto(f"{live_server.url}/browse/series/")
        preview.get_by_role("link", name="Open the set").click()
        expect(
            page.get_by_role("heading", level=1, name="Talmud Bavli")
        ).to_be_visible()

        page.get_by_role("link", name="Edit").click()
        expect(page.get_by_label("Volume specification")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestIngestPages:
    @patch("ingest.views.isbn_lookup")
    def test_an_isbn_looked_up_and_its_record_confirmed(
        self, mock_lookup, page, live_server, staff_user
    ):
        mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan/")
        expect(page.get_by_text("No scans to review.")).to_be_visible()

        page.get_by_label("ISBN").fill("0875847625")
        page.get_by_role("button", name="Look up").click()
        page.get_by_role("link", name="Use this record").first.click()
        choose(page, "Shelf", "Add “Floor 3” as a new", typed="Floor 3")
        page.get_by_role("button", name="Add to catalog").click()
        expect(page.get_by_role("status")).to_contain_text("Added ")

        page.goto(f"{live_server.url}/ingest/queue/")
        expect(page.get_by_role("heading", level=1)).to_be_visible()

    def test_a_record_typed_in_and_edited(self, page, live_server, staff_user):
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/new/")
        page.get_by_label("Title", exact=True).fill("A book typed in")
        choose(page, "Language", "Hebrew", typed="heb")
        page.get_by_role("button", name="Add record").click()
        page.get_by_role("status").get_by_role(
            "link", name="A book typed in"
        ).click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "A book typed in"
        )

        page.get_by_role("link", name="Edit").click()
        expect(page.get_by_role("button", name="Save changes")).to_be_visible()

    @patch("ingest.views.title_search", side_effect=_found_on_title_search)
    @patch(
        "ingest.views.extract_metadata_from_image",
        return_value=(SAMPLE_OCR_RESPONSE, SAMPLE_USAGE),
    )
    def test_a_title_page_photographed_read_and_searched(
        self, _ocr, _search, page, live_server, staff_user
    ):
        page.set_viewport_size(WIDE)
        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.get_by_role("img", name="QR code")).to_be_visible()

        page.get_by_label("Take or choose a photo").set_input_files(
            FIXTURE_IMAGE
        )
        page.get_by_role("button", name="Read this photograph").click()
        expect(page.get_by_text("Read from the photo")).to_be_visible()

        page.get_by_role("button", name="Search catalogs").click()
        expect(
            page.get_by_role("link", name="Use this record").first
        ).to_be_visible()


@pytest.fixture
def camera_browser(playwright):
    """A browser with a fake camera, which shows a test pattern."""
    browser = playwright.chromium.launch(
        args=[
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
        ]
    )
    yield browser
    browser.close()


@pytest.mark.django_db(transaction=True)
def test_the_phone_pages_and_the_camera(
    camera_browser, live_server, staff_user
):
    """The barcode reader is WebAssembly, which the policy has to allow
    for the camera to read anything at all."""
    context = camera_browser.new_context()
    violations = watch_policy_violations(context)
    phone = context.new_page()

    phone.goto(live_server.url + phone_path(staff_user))
    phone.get_by_role("button", name="Scan with the camera").click()
    expect(
        phone.get_by_text("Hold the barcode inside the box")
    ).to_be_visible()
    phone.get_by_role("button", name="Stop scanning").click()

    phone.goto(live_server.url + phone_path(staff_user, "title"))
    expect(phone.get_by_label("Take a photo")).to_be_attached()

    phone.goto(f"{live_server.url}/ingest/phone-auth/not-a-code/")
    expect(phone.get_by_role("heading", level=1)).to_be_visible()

    phone.evaluate("0")
    assert violations == []


@pytest.mark.django_db(transaction=True)
class TestAdminAndSignInPages:
    def test_the_admin(self, page, live_server, sample_record):
        User.objects.create_superuser(
            username="admin", password="admin-pass-5512", email="a@b.example"
        )
        page.goto(f"{live_server.url}/admin/")
        page.get_by_label("Username").fill("admin")
        page.get_by_label("Password").fill("admin-pass-5512")
        page.get_by_role("button", name="Log in").click()
        expect(
            page.get_by_role("link", name="Records", exact=True)
        ).to_be_visible()

        page.goto(
            f"{live_server.url}/admin/catalog/record/"
            f"{sample_record.pk}/change/"
        )
        expect(
            page.get_by_role("button", name=re.compile("^Choose all"))
        ).to_have_count(3)
        # A person's box looks names up as it is typed in, through the
        # admin's autocomplete.
        page.get_by_role("combobox", name="Brown, John Seely").click()
        expect(page.get_by_role("option", name="Duguid, Paul")).to_be_visible()
        page.keyboard.press("Escape")

        page.goto(f"{live_server.url}/admin/catalog/spellinggroup/add/")
        expect(page.get_by_text("Already joined")).to_be_visible()

    def test_the_gate_the_login_and_the_password_change(
        self, page, live_server, staff_user, settings
    ):
        settings.SITE_PASSWORD = "open-sesame"
        page.goto(live_server.url)
        # The gate page's own style, which the policy admits by nonce.
        assert page.evaluate("getComputedStyle(document.body).display") == (
            "flex"
        )
        page.get_by_label("Site password").fill("not-it")
        page.get_by_role("button", name="Enter").click()
        expect(page.get_by_text("That password is not right.")).to_be_visible()
        page.get_by_label("Site password").fill("open-sesame")
        page.get_by_role("button", name="Enter").click()

        page.get_by_role("link", name="Log in").click()
        page.get_by_label("Username").fill("testadmin")
        page.get_by_label("Password").fill("testpass123")
        page.get_by_role("button", name="Log in").click()
        open_account_menu(page)
        page.get_by_role("link", name="Change password").click()
        expect(page.get_by_label("Old password")).to_be_visible()


# --- The admin, page by page ---
#
# Every model registered in the admin, read from the registry when the
# tests are collected, so that one registered later is visited too.
ADMIN_MODELS = sorted(
    f"{model._meta.app_label}.{model._meta.model_name}"
    for model in admin.site._registry
)

_ACCESS = {
    "user_agent": "Mozilla/5.0",
    "ip_address": "192.0.2.10",
    "username": "someone",
    "http_accept": "text/html",
    "path_info": "/accounts/login/",
}


def _indexed_record(user):
    record = Record.objects.create(
        title="Sefer ha-Ikkarim",
        language="heb",
        source_catalog="NLI",
        created_by=user,
    )
    index_record(record)
    return record


def _make(label, user):
    """Saved objects of the model *label*, for its admin pages to show:
    two shelves, so that merging them has a question to ask, and one of
    anything else."""
    makers = {
        "auth.group": lambda: [Group.objects.create(name="Catalogers")],
        "auth.user": lambda: [
            User.objects.create_user("reader", password="reader-pass-5512")
        ],
        "axes.accessattempt": lambda: [
            AccessAttempt.objects.create(
                **_ACCESS, get_data="", post_data="", failures_since_start=1
            )
        ],
        "axes.accesslog": lambda: [AccessLog.objects.create(**_ACCESS)],
        "axes.accessfailurelog": lambda: [
            AccessFailureLog.objects.create(**_ACCESS, locked_out=True)
        ],
        "catalog.record": lambda: [_indexed_record(user)],
        "catalog.author": lambda: [Author.objects.create(name="Albo, Joseph")],
        "catalog.subject": lambda: [
            Subject.objects.create(heading="Jewish philosophy", source="LC")
        ],
        "catalog.publisher": lambda: [
            Publisher.objects.create(name="Mosad ha-Rav Kook")
        ],
        "catalog.series": lambda: [Series.objects.create(title="Shas")],
        "catalog.location": lambda: [
            Location.objects.create(label="Floor 1"),
            Location.objects.create(label="Floor 2"),
        ],
        "catalog.spellinggroup": lambda: [
            SpellingGroup.objects.create(spellings="Moshe\nMoyshe")
        ],
        "ingest.scanresult": lambda: [
            ScanResult.objects.create(
                scan_type="isbn", isbn="9780875847627", scanned_by=user
            )
        ],
        "ingest.apiusagelog": lambda: [
            APIUsageLog.objects.create(api="anthropic", user=user)
        ],
    }
    assert label in makers, (
        f"{label} is in the admin: add a way to make one to _make"
    )
    return makers[label]()


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser(
        username="admin", password="admin-pass-5512", email="a@b.example"
    )


def _sign_in(page, live_server, user):
    """Sign *user* in by the session cookie; the admin's own login form
    is visited in TestAdminAndSignInPages."""
    client = Client()
    client.force_login(user)
    cookie = client.cookies[django_settings.SESSION_COOKIE_NAME]
    page.context.add_cookies(
        [
            {
                "name": django_settings.SESSION_COOKIE_NAME,
                "value": cookie.value,
                "url": live_server.url,
            }
        ]
    )


def _as(user):
    """A request from *user*, to ask a ModelAdmin what it allows."""
    request = RequestFactory().get("/admin/")
    request.user = user
    return request


def _visit(page, url):
    response = page.goto(url)
    assert response.ok, f"{url} answered {response.status}"
    return response


def _own_urls(model_admin):
    """The URLs a ModelAdmin adds to the ones every ModelAdmin has, by
    overriding get_urls: Django's user admin adds the password page."""
    plain = {
        str(url.pattern)
        for url in admin.ModelAdmin(
            model_admin.model, model_admin.admin_site
        ).get_urls()
    }
    return [
        str(url.pattern)
        for url in model_admin.get_urls()
        if str(url.pattern) not in plain
    ]


def _site_urls():
    """The URLs the site adds to Django's admin site, other than the
    list of each app, which test_the_admins_own_pages visits."""
    plain = {str(url.pattern) for url in DjangoAdminSite().get_urls()}
    return [
        url
        for url in admin.site.get_urls()
        if isinstance(url, URLPattern)
        and str(url.pattern) not in plain
        and url.name != "app_list"
    ]


def _a_word(obj):
    """A word from the object's name, to search the list for."""
    words = re.findall(r"[^\W\d_]{3,}", str(obj))
    return words[0] if words else "a"


def _apply_a_filter(page):
    """Choose the first value of the first filter that offers one."""
    filters = page.get_by_role("search", name="Filter")
    for group in filters.get_by_role("group").all():
        choices = group.get_by_role("link")
        if choices.count() > 1:
            with page.expect_navigation() as answer:
                choices.nth(1).click()
            assert answer.value.ok
            return
    pytest.fail("no filter offers a value to choose")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("label", ADMIN_MODELS)
def test_a_model_in_the_admin(label, page, live_server, superuser):
    """Its list, searched and filtered where it can be; its add page;
    one object's change, history and delete pages; any page of its own;
    and each of its actions on the listed rows, up to the page that asks
    to confirm. An action that asks nothing runs, on objects made for
    the test."""
    ensure_fts_table()
    model = apps.get_model(label)
    model_admin = admin.site._registry[model]
    request = _as(superuser)
    obj = _make(label, superuser)[0]
    _sign_in(page, live_server, superuser)
    meta = model._meta
    name = f"admin:{meta.app_label}_{meta.model_name}"
    changelist = live_server.url + reverse(f"{name}_changelist")

    _visit(page, changelist)
    if model_admin.get_search_fields(request):
        search = page.get_by_role("textbox", name="Search")
        search.fill(_a_word(obj))
        with page.expect_navigation() as answer:
            search.press("Enter")
        assert answer.value.ok
    if model_admin.get_list_filter(request):
        _apply_a_filter(page)

    if model_admin.has_add_permission(request):
        _visit(page, live_server.url + reverse(f"{name}_add"))
    _visit(page, live_server.url + reverse(f"{name}_change", args=[obj.pk]))
    _visit(page, live_server.url + reverse(f"{name}_history", args=[obj.pk]))
    if model_admin.has_delete_permission(request, obj):
        _visit(
            page, live_server.url + reverse(f"{name}_delete", args=[obj.pk])
        )
        expect(
            page.get_by_text("Are you sure you want to delete")
        ).to_be_visible()
    for pattern in _own_urls(model_admin):
        path, arguments = re.subn(r"<[^>]+>", str(obj.pk), pattern)
        assert arguments <= 1, f"{label}: say what {pattern} takes"
        _visit(page, changelist + path)

    _visit(page, changelist)
    actions = page.get_by_role("combobox", name="Action:")
    names = (
        actions.evaluate("s => [...s.options].map(o => o.value)")
        if actions.count()
        else []
    )
    for action in filter(None, names):
        if not model._default_manager.exists():
            _make(label, superuser)
        _visit(page, changelist)
        page.get_by_role(
            "checkbox", name="Select all objects on this page for an action"
        ).check()
        page.get_by_role("combobox", name="Action:").select_option(action)
        with page.expect_navigation() as answer:
            page.get_by_role("button", name="Run").click()
        assert answer.value.ok, f"{label}: {action} answered {answer.value}"
    page.evaluate("0")


@pytest.mark.django_db(transaction=True)
def test_the_admins_own_pages(page, live_server, superuser):
    """The index, each app's list, the password change, any page the
    site adds, View site and Log out."""
    _sign_in(page, live_server, superuser)
    _visit(page, live_server.url + reverse("admin:index"))
    for app_label in sorted({m._meta.app_label for m in admin.site._registry}):
        _visit(
            page, live_server.url + reverse("admin:app_list", args=[app_label])
        )
    for url in _site_urls():
        assert not url.pattern.converters, f"say what {url.pattern} takes"
        _visit(page, f"{live_server.url}/admin/{url.pattern}")

    _visit(page, live_server.url + reverse("admin:password_change"))
    expect(page.get_by_label("Old password")).to_be_visible()
    _visit(page, live_server.url + reverse("admin:password_change_done"))

    _visit(page, live_server.url + reverse("admin:index"))
    with page.expect_navigation() as answer:
        page.get_by_role("link", name="View site").click()
    assert answer.value.ok
    expect(page).to_have_url(f"{live_server.url}/")

    _visit(page, live_server.url + reverse("admin:index"))
    page.get_by_role("button", name="Log out").click()
    # LOGOUT_REDIRECT_URL is the catalog, for the admin's log out too.
    expect(page.get_by_role("link", name="Log in")).to_be_visible()
    expect(page).to_have_url(f"{live_server.url}/")
    page.evaluate("0")
