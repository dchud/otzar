"""The queue's count, sent with every htmx answer to a cataloger."""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from ingest.models import ScanResult
from tests.scans import scan_with

pytestmark = pytest.mark.django_db

HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def user():
    return User.objects.create_user("cataloger", password="pw")


@pytest.fixture
def client(client, user):
    client.force_login(user)
    return client


def test_only_scans_waiting_for_review_are_counted(user):
    scan_with({"title": "Waiting"}, scanned_by=user)
    scan_with({"title": "Also waiting"}, scanned_by=user)
    scan_with({"title": "Added"}, scanned_by=user, status="confirmed")
    scan_with({"title": "Discarded"}, scanned_by=user, status="discarded")
    ScanResult.objects.create(scan_type="ocr", status="awaiting_ocr")
    assert ScanResult.queue_count() == 2


def test_an_htmx_answer_carries_the_count(client, user):
    scan_with({"title": "Waiting"}, scanned_by=user)
    response = client.get("/ingest/scan/poll/", **HTMX)
    assert response["X-Queue-Count"] == "1"


def test_an_answer_with_nothing_new_carries_it_too(client, user):
    listed = scan_with({"title": "Listed already"}, scanned_by=user)
    response = client.get("/ingest/scan/poll/", {"seen": listed.pk}, **HTMX)
    assert response.status_code == 204
    assert response["X-Queue-Count"] == "1"


def test_it_counts_every_catalogers_scans(client):
    other = User.objects.create_user("another", password="pw")
    scan_with({"title": "Someone else's"}, scanned_by=other)
    response = client.get(reverse("title_page_poll"), **HTMX)
    assert response.status_code == 200
    assert response["X-Queue-Count"] == "1"


def test_a_page_load_does_not_carry_it(client, user):
    scan_with({"title": "Waiting"}, scanned_by=user)
    response = client.get("/ingest/scan/")
    assert "X-Queue-Count" not in response


def test_no_count_goes_to_someone_not_signed_in(client, user):
    scan_with({"title": "Waiting"}, scanned_by=user)
    client.logout()
    response = client.get("/ingest/scan/poll/", **HTMX)
    assert "X-Queue-Count" not in response
