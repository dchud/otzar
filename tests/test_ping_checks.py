"""The system checks that warn when a scheduled job tells nobody of a
failure."""

import pytest
from django.core.checks import run_checks

from otzar.checks import check_ping_urls


def ids(messages):
    return [m.id for m in messages]


def test_warns_for_each_empty_ping_url(settings):
    settings.DEBUG = False
    settings.BACKUP_PING_URL = ""
    settings.STAGING_SWEEP_PING_URL = ""

    warnings = check_ping_urls(None)

    assert ids(warnings) == ["otzar.W002", "otzar.W003"]
    assert "BACKUP_PING_URL is empty" in warnings[0].msg
    assert warnings[0].hint == "Set it with: just env-set BACKUP_PING_URL"


def test_warns_only_for_the_one_that_is_empty(settings):
    settings.DEBUG = False
    settings.BACKUP_PING_URL = "https://hc-ping.example/uuid"
    settings.STAGING_SWEEP_PING_URL = ""

    assert ids(check_ping_urls(None)) == ["otzar.W003"]


def test_silent_with_both_set(settings):
    settings.DEBUG = False
    settings.BACKUP_PING_URL = "https://hc-ping.example/a"
    settings.STAGING_SWEEP_PING_URL = "https://hc-ping.example/b"

    assert check_ping_urls(None) == []


def test_silent_with_debug(settings):
    """A development machine runs no scheduled jobs."""
    settings.DEBUG = True
    settings.BACKUP_PING_URL = ""
    settings.STAGING_SWEEP_PING_URL = ""

    assert check_ping_urls(None) == []


@pytest.mark.django_db
def test_runs_with_the_registered_checks(settings):
    settings.DEBUG = False
    settings.BACKUP_PING_URL = ""

    assert "otzar.W002" in ids(run_checks())
