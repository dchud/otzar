"""What makes the local server restart."""

import pytest
from django.conf import settings
from watchdog.utils.patterns import match_any_paths


@pytest.mark.parametrize(
    "path, restarts",
    [
        ("ingest/views.py", True),
        ("tmp/probe.py", False),
        ("tmp/wt/copy/ingest/views.py", False),
        ("tmp/wt/copy/tests/e2e/test_ingest.py", False),
    ],
)
def test_a_copy_of_the_repository_under_tmp_does_not(path, restarts):
    assert restarts == match_any_paths(
        [str(settings.BASE_DIR / path)],
        included_patterns=["*.py"],
        excluded_patterns=settings.RUNSERVER_PLUS_EXCLUDE_PATTERNS,
    )
