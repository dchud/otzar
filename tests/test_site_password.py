"""The site password gate, and the system check that it is on."""

from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache, caches
from django.core.checks import Tags, run_checks
from django.test import Client, override_settings

from otzar.checks import check_site_password
from tests.phones import phone_path

GATE = "This site requires a password"


@pytest.fixture
def gate(settings):
    settings.SITE_PASSWORD = "open-sesame"


@pytest.fixture
def user(db):
    return User.objects.create_user(
        username="alice", password="right-password"
    )


def _is_gate(response):
    return GATE in response.content.decode()


def _pass_gate(client, path="/"):
    return client.post(path, {"site_password": "open-sesame"})


@pytest.mark.django_db
@pytest.mark.usefixtures("gate")
class TestGate:
    def test_right_password_opens_the_gate(self):
        client = Client()
        _pass_gate(client)

        assert client.session["site_password_ok"] is True
        assert not _is_gate(client.get("/"))

    def test_wrong_password_keeps_the_gate_shut(self):
        client = Client()
        response = client.post("/", {"site_password": "open-sesamE"})

        assert _is_gate(response)
        assert "site_password_ok" not in client.session

    def test_missing_field_keeps_the_gate_shut(self):
        response = Client().post("/", {})

        assert _is_gate(response)

    def test_accepted_password_redirects_to_the_same_url(self):
        client = Client()
        response = _pass_gate(client, "/accounts/login/?next=/ingest/")

        assert response.status_code == 303
        assert response["Location"] == "/accounts/login/?next=/ingest/"

    def test_redirect_stays_on_this_host(self):
        response = Client().post(
            "/",
            {"site_password": "open-sesame"},
            PATH_INFO="//evil.example/page",
        )

        assert response.status_code == 303
        assert response["Location"].startswith("/%2F")

    @pytest.mark.parametrize("path", ["/accounts/login/", "/admin/login/"])
    def test_login_pages_are_behind_the_gate(self, path):
        response = Client().get(path)

        assert _is_gate(response)
        assert 'name="username"' not in response.content.decode()

    def test_login_post_without_the_gate_never_authenticates(self, user):
        from axes.models import AccessAttempt

        with patch("django.contrib.auth.forms.authenticate") as authenticate:
            response = Client().post(
                "/accounts/login/",
                {"username": "alice", "password": "wrong"},
                REMOTE_ADDR="198.51.100.7",
            )

        assert _is_gate(response)
        authenticate.assert_not_called()
        assert AccessAttempt.objects.count() == 0

    def test_login_after_the_gate(self, user):
        client = Client()
        _pass_gate(client, "/accounts/login/")

        response = client.post(
            "/accounts/login/",
            {"username": "alice", "password": "right-password"},
        )

        assert response.status_code == 302
        assert client.session["_auth_user_id"]

    def test_logout_keeps_the_gate_open(self, user):
        client = Client()
        _pass_gate(client, "/accounts/login/")
        client.post(
            "/accounts/login/",
            {"username": "alice", "password": "right-password"},
        )

        client.post("/accounts/logout/")

        assert "_auth_user_id" not in client.session
        assert not _is_gate(client.get("/"))

    def test_logout_without_the_gate_flag_leaves_the_gate_shut(self, user):
        # A phone logged in by its QR token never saw the gate, so
        # logging out must not open it.
        client = Client()
        client.force_login(user)

        client.post("/accounts/logout/")

        assert _is_gate(client.get("/"))

    def test_other_ingest_paths_are_behind_the_gate(self):
        assert _is_gate(Client().get("/ingest/"))

    def test_health_check_is_exempt(self):
        response = Client().get("/health/")

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


@pytest.mark.django_db
@pytest.mark.usefixtures("gate")
class TestPhoneHandoffThroughTheGate:
    def test_a_link_signs_in_and_reaches_the_scan_page(self, user):
        client = Client()

        response = client.get(phone_path(user, "title"))

        assert response.status_code == 302
        assert response.url == "/ingest/scan-title/"
        page = client.get("/ingest/scan-title/")
        assert page.status_code == 200
        assert not _is_gate(page)

    def test_a_link_that_does_not_work_opens_nothing(self, user):
        client = Client()

        response = client.get("/ingest/phone-auth/made-up/")

        assert response.status_code == 410
        assert _is_gate(client.get("/"))


@pytest.mark.django_db
@pytest.mark.usefixtures("gate")
class TestGuessing:
    """An address gets ten wrong passwords, then waits an hour."""

    def _guess(self, password="wrong", address="198.51.100.7"):
        return Client().post(
            "/", {"site_password": password}, REMOTE_ADDR=address
        )

    def test_a_wrong_password_is_said_to_be_wrong(self):
        assert "not right" in self._guess().content.decode()
        assert "not right" not in Client().get("/").content.decode()

    def test_the_right_password_is_refused_after_ten_wrong_ones(self):
        assert [self._guess().status_code for _ in range(10)] == [200] * 10

        response = self._guess("open-sesame")

        assert response.status_code == 429
        assert "Try again in an hour" in response.content.decode()

    def test_another_address_is_not_affected(self):
        for _ in range(10):
            self._guess()

        response = self._guess("open-sesame", address="203.0.113.9")

        assert response.status_code == 303

    def test_the_right_password_clears_the_count(self):
        for _ in range(9):
            self._guess()
        self._guess("open-sesame")

        assert self._guess().status_code == 200
        assert self._guess("open-sesame").status_code == 303

    def test_the_count_runs_out(self):
        for _ in range(10):
            self._guess()
        caches["gate"].clear()

        assert self._guess("open-sesame").status_code == 303

    def test_the_count_outlasts_a_full_default_cache(self, tmp_path):
        # Catalog answers fill the default cache in ordinary use, and a
        # file cache that holds MAX_ENTRIES deletes a third of its
        # entries at random on the next write.
        file_cache = "django.core.cache.backends.filebased.FileBasedCache"
        caches_as_in_settings = {
            "default": {
                "BACKEND": file_cache,
                "LOCATION": tmp_path / "cache",
                "OPTIONS": {"MAX_ENTRIES": 5},
            },
            "gate": {"BACKEND": file_cache, "LOCATION": tmp_path / "gate"},
        }
        with override_settings(CACHES=caches_as_in_settings):
            for _ in range(10):
                self._guess()
            for n in range(50):
                cache.set(f"answer-{n}", "<searchRetrieveResponse/>")

            response = self._guess("open-sesame")

        assert response.status_code == 429

    def test_a_form_sent_without_a_password_is_not_a_guess(self):
        for _ in range(11):
            Client().post("/ingest/new/", {"title": "A book"})

        assert self._guess("open-sesame", "127.0.0.1").status_code == 303

    def test_someone_logged_in_is_not_refused(self, user):
        client = Client(REMOTE_ADDR="198.51.100.7")
        client.force_login(user)
        for _ in range(10):
            self._guess()

        assert client.get("/").status_code == 200


class TestSitePasswordCheck:
    def test_warns_without_debug_and_without_a_password(self, settings):
        settings.DEBUG = False
        settings.SITE_PASSWORD = ""

        warnings = check_site_password(None)

        assert [w.id for w in warnings] == ["otzar.W001"]

    def test_silent_with_a_password(self, settings):
        settings.DEBUG = False
        settings.SITE_PASSWORD = "open-sesame"

        assert check_site_password(None) == []

    def test_silent_with_debug(self, settings):
        settings.DEBUG = True
        settings.SITE_PASSWORD = ""

        assert check_site_password(None) == []

    def test_runs_with_the_registered_checks(self, settings):
        settings.DEBUG = False
        settings.SITE_PASSWORD = ""

        messages = run_checks(
            tags=[Tags.security], include_deployment_checks=True
        )

        assert "otzar.W001" in [m.id for m in messages]
