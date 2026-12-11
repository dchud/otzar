"""The Tailwind CLI that builds the stylesheet."""

import re

from django.conf import settings


def test_the_cli_version_is_pinned():
    """Every build compiles the stylesheet with one known release.

    Unset or "latest", the version is looked up on GitHub at build time,
    and a lookup that fails falls back to the library's own older
    default, so two builds of one commit could differ.
    """
    assert re.fullmatch(r"\d+\.\d+\.\d+", settings.TAILWIND_CLI_VERSION)
