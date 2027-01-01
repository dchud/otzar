"""The system checks every management command runs."""

import pytest
from django.core.checks import run_checks


@pytest.mark.django_db
def test_nothing_outside_the_project_warns():
    """Every management command runs the system checks and prints what
    they find, so a warning from Django or a library would show in every
    deploy and every scheduled job. The project's own warnings are left
    out: they name deployment settings the tests leave empty."""
    found = [
        f"{message.id}: {message.msg}"
        for message in run_checks()
        if not (message.id or "").startswith("otzar.")
    ]
    assert found == []
