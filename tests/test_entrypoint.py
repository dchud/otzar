"""entrypoint.sh refuses to serve with DEBUG on.

Each run stops before anything is started: at the DEBUG check, or, past
it, at the check that DATA_DIR is set, which these runs leave unset.
The commands it would start are stand-ins that fail, so a run that got
past both checks would end at once rather than serve.
"""

import os
import subprocess
from pathlib import Path

import pytest

ENTRYPOINT = Path(__file__).resolve().parent.parent / "entrypoint.sh"


@pytest.fixture
def stand_ins(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("python", "gunicorn", "litestream", "litestream-config"):
        command = bin_dir / name
        command.write_text(f"#!/bin/sh\necho 'ran {name}' >&2\nexit 3\n")
        command.chmod(0o755)
    return bin_dir


@pytest.fixture
def start(stand_ins):
    def start(*args, **env):
        return _start(stand_ins, *args, **env)

    return start


def _start(bin_dir, *args, **env):
    environ = {
        name: value
        for name, value in os.environ.items()
        if name not in ("DEBUG", "ALLOW_DEBUG", "DATA_DIR")
    }
    environ["PATH"] = f"{bin_dir}{os.pathsep}{environ['PATH']}"
    # Outside the image, the start's step goes beside the stand-ins.
    environ["START_STEP"] = str(bin_dir.parent / "start-step")
    return subprocess.run(
        ["sh", str(ENTRYPOINT), *args],
        env={**environ, **env},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize("value", ["true", "True", "1", "yes"])
@pytest.mark.parametrize("args", [(), ("serve",)], ids=["start", "serve"])
def test_debug_on_is_refused(start, value, args):
    result = start(*args, DEBUG=value)
    assert result.returncode == 1
    assert "DEBUG is true" in result.stderr


@pytest.mark.parametrize("env", [{}, {"DEBUG": "false"}, {"DEBUG": ""}])
def test_debug_off_or_unset_goes_on(start, env):
    result = start(**env)
    assert result.returncode == 1
    assert "DATA_DIR is not set" in result.stderr


def test_allow_debug_lets_debug_through(start):
    result = start(DEBUG="true", ALLOW_DEBUG="true")
    assert result.returncode == 1
    assert "DATA_DIR is not set" in result.stderr
