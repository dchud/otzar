"""The environment the suite runs in: the development settings.

DEBUG is false unless set, and a checkout with no .env of its own, such
as a git worktree, would otherwise run the suite against the production
settings, which refuse to start without a SECRET_KEY. DEBUG set in the
environment that starts pytest still wins.

This is a plugin, named with -p in pyproject.toml, rather than a
conftest.py: pytest-django imports the settings before it reads any
conftest.py, and a plugin named that way is imported before that.
"""

import os

os.environ.setdefault("DEBUG", "true")
