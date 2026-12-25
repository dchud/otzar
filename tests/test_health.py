"""The health check that the deploy and an outside monitor request."""

import logging
from unittest.mock import patch

import pytest
from django.db import OperationalError
from django.test import Client


@pytest.mark.django_db
def test_healthy_answers_ok():
    response = Client().get("/health/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_a_failed_query_answers_503_without_the_error_text(caplog):
    """The error names the database file; that goes to the log, not to
    whoever asked."""
    error = OperationalError("unable to open database file /data/db.sqlite3")

    with (
        patch("otzar.urls.connection.cursor", side_effect=error),
        caplog.at_level(logging.ERROR, logger="otzar.urls"),
    ):
        response = Client().get("/health/")

    assert response.status_code == 503
    assert response.json() == {"status": "error"}
    assert "/data/db.sqlite3" not in response.content.decode()
    assert "/data/db.sqlite3" in caplog.text
