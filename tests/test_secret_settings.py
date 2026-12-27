"""A secret setting is taken only by asking for it.

``just env-set`` runs ``scripts/env-set.sh``, which refuses a secret
given as KEY=VALUE before anything goes over SSH, and ``app.sh
env-set`` on the instance refuses it too. Both read the list from
``deploy/env-file.sh``. Stand-ins for ``ssh`` and ``docker`` on the PATH
write their arguments to a log.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SECRETS = [
    "SECRET_KEY",
    "SITE_PASSWORD",
    "ANTHROPIC_API_KEY",
    "BACKUP_PING_URL",
    "STAGING_SWEEP_PING_URL",
]


def stand_in(bin_dir, name, log):
    script = bin_dir / name
    script.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
    script.chmod(0o755)


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".env").write_text("DEBUG=false\nSITE_PASSWORD=old\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("ssh", "docker"):
        stand_in(bin_dir, name, tmp_path / f"{name}.log")
    return tmp_path


def run(home, *command):
    """Run *command* with no terminal, as the instance's scripts see a
    value passed on the command line."""
    env = {
        **os.environ,
        "OTZAR_HOME": str(home),
        "DEPLOY_HOST": "the-instance",
        "PATH": f"{home / 'bin'}{os.pathsep}{os.environ['PATH']}",
    }
    return subprocess.run(
        ["bash", *map(str, command)],
        cwd=home,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def logged(home, name):
    log = home / f"{name}.log"
    return log.read_text() if log.exists() else ""


def the_secrets_in_the_list():
    script = (
        f'source "{ROOT / "deploy" / "env-file.sh"}"; '
        'printf "%s\\n" "${SECRET_SETTINGS[@]}"'
    )
    done = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


def test_the_list_names_the_secrets():
    assert the_secrets_in_the_list() == SECRETS


class TestFromThisMachine:
    @pytest.mark.parametrize("secret", SECRETS)
    def test_a_secrets_value_is_not_sent(self, home, secret):
        done = run(home, ROOT / "scripts" / "env-set.sh", f"{secret}=xyz")
        assert done.returncode == 1
        assert done.stderr == (
            f"env-set: {secret} is a secret; name it alone, as just env-set "
            f"{secret}, and type it when asked\n"
        )
        assert logged(home, "ssh") == ""

    def test_one_secret_stops_the_others_too(self, home):
        done = run(
            home,
            ROOT / "scripts" / "env-set.sh",
            "OCR_DAILY_CALL_CAP=40",
            "SITE_PASSWORD=xyz",
        )
        assert done.returncode == 1
        assert logged(home, "ssh") == ""

    def test_a_secret_named_alone_and_other_values_are_sent(self, home):
        done = run(
            home,
            ROOT / "scripts" / "env-set.sh",
            "OCR_DAILY_CALL_CAP=40",
            "SITE_PASSWORD",
        )
        assert done.returncode == 0, done.stderr
        assert logged(home, "ssh") == (
            "the-instance sudo /opt/otzar/app.sh env-set "
            "OCR_DAILY_CALL_CAP=40 SITE_PASSWORD\n"
        )


class TestOnTheInstance:
    @pytest.mark.parametrize("secret", SECRETS)
    def test_a_secrets_value_is_refused(self, home, secret):
        done = run(home, ROOT / "deploy" / "app.sh", "env-set", f"{secret}=x")
        assert done.returncode == 1
        assert f"app: {secret} is a secret" in done.stderr
        assert (home / ".env").read_text() == (
            "DEBUG=false\nSITE_PASSWORD=old\n"
        )
        assert logged(home, "docker") == ""

    def test_any_other_value_is_written(self, home):
        done = run(
            home,
            ROOT / "deploy" / "app.sh",
            "env-set",
            "OCR_DAILY_CALL_CAP=40",
        )
        assert done.returncode == 0, done.stderr
        assert (home / ".env").read_text() == (
            "DEBUG=false\nSITE_PASSWORD=old\nOCR_DAILY_CALL_CAP=40\n"
        )
        assert "up -d app" in logged(home, "docker")
