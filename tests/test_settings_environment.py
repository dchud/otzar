"""Where the settings read their environment from.

Each test imports a copy of the settings package in a fresh interpreter,
in a directory of its own: the test process has already imported the
real one, and the checkout's own .env, if it has one, must not reach
these.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent

_READ = """
import json
from otzar import settings
print(json.dumps({
    "debug": settings.DEBUG,
    "hosts": settings.ALLOWED_HOSTS,
    "data_dir": str(settings.DATA_DIR),
}))
"""


@pytest.fixture
def project(tmp_path):
    """A copy of the settings package as a project of its own, inside
    an outer directory whose .env names other hosts and another data
    directory, as an outer checkout's does for a worktree within it."""
    (tmp_path / ".env").write_text(
        "DEBUG=true\nALLOWED_HOSTS=outer.example\nDATA_DIR=outer-data\n"
    )
    root = tmp_path / "checkout" / "tmp" / "worktree"
    shutil.copytree(
        BASE_DIR / "otzar",
        root / "otzar",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return root


def _read(project, cwd=None, **env):
    """The settings the copy in *project* reads, started from *cwd*."""
    environ = {
        name: value
        for name, value in os.environ.items()
        if name not in ("DEBUG", "SECRET_KEY", "ALLOWED_HOSTS")
        and name not in ("DATA_DIR", "DJANGO_SETTINGS_MODULE")
    }
    result = subprocess.run(
        [sys.executable, "-c", _READ],
        cwd=cwd or project,
        env={**environ, "PYTHONPATH": str(project), **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result


def test_only_the_projects_own_env_file_is_read(project):
    result = _read(project, SECRET_KEY="k" * 50)
    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["hosts"] == ["localhost", "127.0.0.1"]
    assert values["debug"] is False


def test_the_env_file_beside_the_settings_package_is_read(project):
    (project / ".env").write_text("DEBUG=true\nALLOWED_HOSTS=own.example\n")
    result = _read(project)
    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["hosts"] == ["own.example"]
    assert values["debug"] is True


def test_without_debug_set_the_fallback_key_is_refused(project):
    result = _read(project)
    assert result.returncode != 0
    assert "SECRET_KEY must be set when DEBUG is false" in result.stderr


def test_a_relative_data_dir_is_taken_from_the_project(project, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = _read(project, cwd=elsewhere, DEBUG="true", DATA_DIR="data")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["data_dir"] == str(
        (project / "data").resolve()
    )


def test_an_absolute_data_dir_is_kept(project, tmp_path):
    result = _read(project, DEBUG="true", DATA_DIR=str(tmp_path / "disk"))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["data_dir"] == str(
        (tmp_path / "disk").resolve()
    )
