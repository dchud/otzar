"""The QR code that signs a phone in, and what that session may do."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from catalog.models import Record
from ingest.models import PhoneLink
from tests.phones import phone_link, phone_path


@pytest.fixture
def user(db):
    return User.objects.create_user(username="alice", password="first-secret")


@pytest.fixture
def owner(db):
    return User.objects.create_superuser(
        username="owner", password="owner-secret"
    )


@pytest.fixture
def computer(user):
    client = Client()
    client.force_login(user)
    return client


def _path_shown(client, target="isbn"):
    """The path in the code the scan page draws."""
    with patch("ingest.views.qrcode.make") as make:
        client.get("/ingest/qr/", {"target": target})
    return "/ingest/" + make.call_args.args[0].split("/ingest/", 1)[1]


def _signed_in(client):
    return client.get("/ingest/queue/").status_code == 200


class TestTheCode:
    @pytest.mark.parametrize("query", ["", "?target=isbn", "?target=title"])
    def test_it_is_a_png_that_is_not_kept(self, computer, query):
        response = computer.get(f"/ingest/qr/{query}")
        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response.content.startswith(b"\x89PNG")
        assert "no-store" in response["Cache-Control"]

    def test_an_unknown_target_is_refused(self, computer):
        assert computer.get("/ingest/qr/?target=bogus").status_code == 400

    def test_it_needs_a_login(self, client):
        assert client.get("/ingest/qr/").status_code == 302

    def test_each_one_drawn_holds_a_new_link(self, computer):
        assert _path_shown(computer) != _path_shown(computer)

    def test_old_links_are_cleared_away(self, computer, user):
        old = phone_link(user)
        PhoneLink.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - PhoneLink.LIFETIME
        )
        computer.get("/ingest/qr/")
        assert not PhoneLink.objects.filter(pk=old.pk).exists()


class TestOpeningTheLink:
    @pytest.mark.parametrize(
        "target,page",
        [("isbn", "/ingest/scan/"), ("title", "/ingest/scan-title/")],
    )
    def test_it_signs_the_phone_in(self, computer, user, target, page):
        phone = Client()
        response = phone.get(_path_shown(computer, target))
        assert response.status_code == 302
        assert response.url == page
        assert phone.session["_auth_user_id"] == str(user.pk)
        assert _signed_in(phone)

    def test_it_works_once(self, computer):
        path = _path_shown(computer)
        Client().get(path)

        second = Client()
        response = second.get(path)

        assert response.status_code == 410
        assert "Scan a new code" in response.content.decode()
        assert not _signed_in(second)

    def test_the_same_phone_may_open_it_twice(self, computer):
        path = _path_shown(computer, "title")
        phone = Client()
        phone.get(path)
        assert phone.get(path).url == "/ingest/scan-title/"

    def test_asking_about_it_does_not_use_it_up(self, computer):
        path = _path_shown(computer)
        assert Client().head(path).status_code == 405
        assert Client().get(path).status_code == 302

    def test_it_stops_working_after_a_few_minutes(self, user):
        link = phone_link(user)
        for age, status in (
            (PhoneLink.LIFETIME, 410),
            (PhoneLink.LIFETIME - timedelta(seconds=30), 302),
        ):
            PhoneLink.objects.filter(pk=link.pk).update(
                created_at=timezone.now() - age
            )
            response = Client().get(f"/ingest/phone-auth/{link.token}/")
            assert response.status_code == status

    def test_a_made_up_link_does_not_work(self, db):
        response = Client().get("/ingest/phone-auth/made-up/")
        assert response.status_code == 410

    def test_logging_out_on_the_computer_cancels_it(self, computer):
        path = _path_shown(computer)
        computer.post("/accounts/logout/")
        assert Client().get(path).status_code == 410

    def test_changing_the_password_cancels_it(self, computer, user):
        path = _path_shown(computer)
        user.set_password("second-secret")
        user.save()
        assert Client().get(path).status_code == 410

    def test_an_account_made_inactive_cancels_it(self, computer, user):
        path = _path_shown(computer)
        User.objects.filter(pk=user.pk).update(is_active=False)
        assert Client().get(path).status_code == 410


class TestThePhonesSession:
    @pytest.fixture
    def phone(self, owner):
        client = Client()
        client.get(phone_path(owner))
        return client

    def test_it_ends_after_twelve_hours_whatever_it_does(self, phone):
        twelve_hours = 12 * 60 * 60
        assert phone.session.get_expiry_age() == pytest.approx(
            twelve_hours, abs=60
        )
        later = timezone.now() + timedelta(hours=11)
        assert phone.session.get_expiry_age(
            modification=later
        ) == pytest.approx(60 * 60, abs=60)

    def test_it_ends_when_the_password_changes(self, phone, owner):
        assert _signed_in(phone)
        owner.set_password("another-secret")
        owner.save()
        assert not _signed_in(phone)

    def test_it_cannot_open_the_admin(self, phone):
        for path in ("/admin/", "/admin/auth/user/"):
            response = phone.get(path)
            assert response.status_code == 302
            assert response.url.startswith("/admin/login/")

    def test_it_cannot_delete_a_record(self, phone):
        record = Record.objects.create(title="Essays")
        response = phone.post(f"/catalog/{record.record_id}/delete/")
        assert response.url.startswith("/admin/login/")
        assert Record.objects.filter(pk=record.pk).exists()

    def test_it_is_not_offered_either(self, phone, owner):
        record = Record.objects.create(title="Essays")
        page = f"/catalog/{record.record_id}/{record.slug}/"
        html = phone.get(page).content.decode()
        assert "Edit" in html
        assert "/admin/" not in html
        assert "Delete record" not in html

        computer = Client()
        computer.force_login(owner)
        html = computer.get(page).content.decode()
        assert "/admin/" in html
        assert "Delete record" in html

    def test_it_cannot_sign_in_another_phone(self, phone):
        assert phone.get("/ingest/qr/").status_code == 403
        assert not PhoneLink.objects.exists()

    def test_logging_in_with_the_password_lifts_the_limits(self, phone):
        phone.post(
            "/accounts/login/",
            {"username": "owner", "password": "owner-secret"},
        )
        assert phone.get("/admin/").status_code == 200
        assert phone.session.get_expiry_age() > 13 * 24 * 60 * 60
