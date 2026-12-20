"""Tests for the git identity the footer reports."""

import re
import subprocess

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory

from otzar import build_info
from otzar.context_processors import site_chrome


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture(autouse=True)
def no_commit_in_environment(monkeypatch):
    """Keep a GIT_COMMIT set in the developer's environment out of the
    checkout tests, which read os.environ."""
    monkeypatch.delenv("GIT_COMMIT", raising=False)


@pytest.fixture
def repo(tmp_path):
    """A checkout with one commit on the default branch."""
    root = tmp_path / "checkout"
    root.mkdir()
    git(root, "init", "-q", "-b", build_info.DEFAULT_BRANCH)
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "commit", "-q", "--allow-empty", "-m", "first")
    return root


def test_reports_the_short_head_commit(repo):
    info = build_info.resolve(repo)

    assert info is not None
    assert info.commit == git(repo, "rev-parse", "HEAD")[:7]


def test_default_branch_is_not_named(repo):
    """Every deployable commit comes from it, so naming it says nothing."""
    assert build_info.resolve(repo).branch is None


def test_other_branches_are_named(repo):
    git(repo, "checkout", "-q", "-b", "fix/leader-default")

    assert build_info.resolve(repo).branch == "fix/leader-default"


def test_detached_head_names_no_branch(repo):
    git(repo, "checkout", "-q", "--detach")

    assert build_info.resolve(repo).branch is None


def test_untagged_checkout_has_no_version(repo):
    assert build_info.resolve(repo).version is None


def test_a_reachable_tag_becomes_the_version(repo):
    git(repo, "tag", "v0.1.0")

    assert build_info.resolve(repo).version == "v0.1.0"


def test_commit_links_to_the_commit_on_github(repo):
    info = build_info.resolve(repo)

    assert info.commit_url == (
        f"https://github.com/dchud/otzar/commit/{info.commit}"
    )


def test_tree_without_git_metadata_reports_nothing(tmp_path):
    export = tmp_path / "export"
    export.mkdir()

    assert build_info.resolve(export) is None


def test_tree_inside_another_checkout_reports_nothing(repo):
    """An unpacked tree is not the repository it happens to sit in."""
    unpacked = repo / "unpacked"
    unpacked.mkdir()

    assert build_info.resolve(unpacked) is None


def test_missing_git_command_reports_nothing(repo, monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(build_info.subprocess, "run", no_git)

    assert build_info.resolve(repo) is None


def test_slow_git_reports_nothing(repo, monkeypatch):
    def hangs(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="git", timeout=5)

    monkeypatch.setattr(build_info.subprocess, "run", hangs)

    assert build_info.resolve(repo) is None


def test_git_commit_from_the_environment_comes_first(repo):
    """An image has no .git; the build passes the commit instead."""
    sha = "0123456789abcdef0123456789abcdef01234567"

    info = build_info.resolve(repo, environ={"GIT_COMMIT": sha})

    assert info == build_info.BuildInfo(commit="0123456")


def test_git_commit_without_a_checkout(tmp_path):
    info = build_info.resolve(tmp_path, environ={"GIT_COMMIT": "ABCDEF1"})

    assert info.commit == "abcdef1"
    assert info.branch is None
    assert info.version is None


@pytest.mark.parametrize("value", ["", "  ", "unknown", "abc12", "g123456"])
def test_a_value_that_is_not_a_commit_is_ignored(tmp_path, value):
    assert build_info.resolve(tmp_path, environ={"GIT_COMMIT": value}) is None


def test_an_invalid_git_commit_falls_back_to_the_checkout(repo):
    info = build_info.resolve(repo, environ={"GIT_COMMIT": "unknown"})

    assert info.commit == git(repo, "rev-parse", "HEAD")[:7]


def _request():
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    return request


def test_context_carries_the_repository_url(settings):
    settings.BUILD_INFO = None

    context = site_chrome(_request())

    assert context["github_url"] == "https://github.com/dchud/otzar"
    assert context["build_info"] is None


def test_the_help_link_is_a_page_of_the_published_docs(settings):
    config = (settings.BASE_DIR / "mkdocs.yml").read_text()
    site = re.search(r"^site_url: (\S+)$", config, re.MULTILINE).group(1)

    assert site_chrome(_request())["help_url"] == f"{site}user-guide/"
    assert (settings.BASE_DIR / "docs" / "user-guide.md").exists()


def test_context_carries_the_build_resolved_at_startup(settings):
    settings.BUILD_INFO = build_info.BuildInfo(commit="abc1234")

    assert site_chrome(_request())["build_info"].commit == "abc1234"
