"""The host scripts ask for a value that is not shown twice, and again
until the two answers match.

``read_hidden`` in ``deploy/env-file.sh`` does the asking for
``configure.sh`` and for ``app.sh env-set``. ``env-set`` is run here on a
terminal, as it insists, with a stand-in for ``docker`` on the PATH.
"""

import os
import pty
import select
import subprocess
import time
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


def read_hidden(answers):
    """What ``read_hidden`` stores, its messages and its status, given
    *answers* one to a line on its input."""
    script = (
        f'source "{DEPLOY / "env-file.sh"}"\n'
        'read_hidden value "A setting" test || exit $?\n'
        'printf "<%s>" "$value"\n'
    )
    done = subprocess.run(
        ["bash", "-c", script],
        input="".join(f"{answer}\n" for answer in answers),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    stored = done.stdout.rpartition("<")[2].rstrip(">")
    return stored, done.stderr, done.returncode


class TestReadHidden:
    def test_two_answers_that_match(self):
        assert read_hidden(["a secret", "a secret"]) == ("a secret", "", 0)

    def test_two_that_differ_are_asked_for_again(self):
        stored, messages, status = read_hidden(
            ["a secret", "a secert", "a secret", "a secret"]
        )
        assert (stored, status) == ("a secret", 0)
        assert messages == "test: the two did not match; type it again\n"

    def test_an_answer_is_kept_but_for_the_spaces_around_it(self):
        value = r"  back\slash $HOME  "
        assert read_hidden([value, value])[0] == r"back\slash $HOME"

    def test_two_empty_answers(self):
        assert read_hidden(["", ""]) == ("", "", 0)

    @pytest.mark.parametrize("answers", [[], ["only once"]])
    def test_no_answer_to_read(self, answers):
        assert read_hidden(answers)[2] == 1


def on_a_terminal(home, answers, *command):
    """Run *command* on a terminal with ``OTZAR_HOME`` at *home*, typing
    *answers* one at a time as it prompts: what it printed and its
    status. ``docker`` writes its arguments to ``docker.log`` there."""
    bin_dir = home / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\necho "$@" >> "$OTZAR_HOME/docker.log"\n')
    docker.chmod(0o755)
    env = {
        **os.environ,
        "OTZAR_HOME": str(home),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
    }

    controller, terminal = pty.openpty()
    process = subprocess.Popen(
        ["bash", *command],
        stdin=terminal,
        stdout=terminal,
        stderr=terminal,
        env=env,
        close_fds=True,
    )
    os.close(terminal)
    output = b""
    pending = [f"{answer}\n".encode() for answer in answers]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        ready, _, _ = select.select([controller], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(controller, 1024)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
            # A prompt ends in ": " and waits for a line.
            if pending and output.endswith(b": "):
                os.write(controller, pending.pop(0))
        elif process.poll() is not None:
            break
    os.close(controller)
    status = process.wait(timeout=10)
    return output.decode(), status


def env_set(home, answers, *args):
    return on_a_terminal(
        home, answers, str(DEPLOY / "app.sh"), "env-set", *args
    )


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".env").write_text("DEBUG=false\nSITE_PASSWORD=old\n")
    return tmp_path


class TestEnvSet:
    def test_a_value_typed_twice_is_written(self, home):
        output, status = env_set(home, ["new one", "new one"], "SITE_PASSWORD")
        assert status == 0, output
        assert (home / ".env").read_text() == (
            "DEBUG=false\nSITE_PASSWORD='new one'\n"
        )
        assert "Again, to check: " in output
        assert "up -d app" in (home / "docker.log").read_text()

    def test_a_mismatch_is_not_written(self, home):
        output, status = env_set(
            home, ["new one", "new oen", "new one", "new one"], "SITE_PASSWORD"
        )
        assert status == 0, output
        assert "app: the two did not match; type it again" in output
        assert "SITE_PASSWORD='new one'" in (home / ".env").read_text()

    def test_a_value_given_is_not_asked_for(self, home):
        output, status = env_set(home, [], "OCR_DAILY_CALL_CAP=50")
        assert status == 0, output
        assert "Again" not in output
        assert "OCR_DAILY_CALL_CAP=50" in (home / ".env").read_text()


class TestConfigure:
    def test_a_mismatch_is_asked_for_again(self, tmp_path):
        shown = ["otzar.example.org", "us-east-1", "a-media", "a-backup", ""]
        hidden = [
            *("a password", "a pasword", "a password", "a password"),
            *("a key", "a key"),
            *("", ""),
            *("", ""),
        ]
        output, status = on_a_terminal(
            tmp_path, [*shown, *hidden], str(DEPLOY / "configure.sh")
        )
        assert status == 0, output
        assert "configure: the two did not match; type it again" in output
        written = (tmp_path / ".env").read_text()
        assert "SITE_PASSWORD='a password'\n" in written
        assert "ANTHROPIC_API_KEY='a key'\n" in written
        assert "BACKUP_PING_URL=\n" in written
