"""Tests for the ``cleanup_staging`` janitor.

Every test here runs a command that deletes files under
``MEDIA_ROOT``, which by default is ``DATA_DIR/media`` -- the
developer's real staging directory. So every test takes the
``media_root`` fixture, including the ones that only exercise rows, and
the command's tests live in this module alone rather than beside the
review-queue tests, where an invocation could be added without that
fixture.
"""

import os
import re
import subprocess
import sys
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from django.contrib.auth.models import User
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils import timezone

from catalog.models import Record, TitlePageImage
from ingest.models import ScanResult
from ingest.photographs import move_to_record

BASE_DIR = Path(__file__).resolve().parent.parent
PING = "https://hc-ping.example/sweep"

# A staged image path in the shape ``staging_image_path`` produces:
# a date tree under ``staging/`` with a random stem.
STAGED = "staging/2026/01/02/8f14e45fceea167a5a36dedd4bea2543.jpg"


@pytest.fixture(autouse=True)
def no_ping_url(settings):
    """No test pings a real check, whatever the developer's .env says."""
    settings.STAGING_SWEEP_PING_URL = ""


@pytest.fixture
def media_root(settings, tmp_path):
    """Point MEDIA_ROOT at a throwaway directory for the whole test."""
    root = tmp_path / "media"
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


def run(*args):
    """Run the command, returning everything it wrote to stdout."""
    out = StringIO()
    call_command("cleanup_staging", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def counts(output):
    """Parse the summary block into ``{label: count}``."""
    parsed = {}
    for line in output.splitlines():
        match = re.match(r"^([A-Za-z][^:]*):\s+(\d+)$", line)
        if match:
            parsed[match.group(1)] = int(match.group(2))
    return parsed


def write_file(media_root, name, age_days=0):
    """Write a file under MEDIA_ROOT and backdate its mtime."""
    path = media_root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not really a jpeg")
    stamp = (timezone.now() - timedelta(days=age_days)).timestamp()
    os.utime(path, (stamp, stamp))
    return path


def make_scan(image="", status="pending", age_days=0, **fields):
    """Create a ScanResult, backdating ``updated_at`` by *age_days*."""
    scan = ScanResult.objects.create(
        scan_type="ocr", status=status, image=image, **fields
    )
    if age_days:
        ScanResult.objects.filter(pk=scan.pk).update(
            updated_at=timezone.now() - timedelta(days=age_days)
        )
    return scan


@pytest.mark.django_db
class TestOrphanSweep:
    def test_orphan_older_than_retention_is_removed(self, media_root):
        path = write_file(media_root, STAGED, age_days=40)

        output = run("--days=30", "--apply")

        assert not path.exists()
        assert STAGED in output
        assert counts(output)["Orphaned images"] == 1

    def test_referenced_file_is_kept(self, media_root):
        path = write_file(media_root, STAGED, age_days=40)
        # A pending scan is never deleted by age, so the only thing
        # that could remove its file is the orphan sweep.
        make_scan(image=STAGED, status="pending", age_days=40)

        output = run("--days=30", "--apply")

        assert path.exists()
        assert counts(output)["Orphaned images"] == 0

    def test_recent_orphan_is_kept(self, media_root):
        path = write_file(media_root, STAGED, age_days=1)

        output = run("--days=30", "--apply")

        assert path.exists()
        assert counts(output)["Orphaned images"] == 0

    def test_files_outside_staging_are_untouched(self, media_root):
        """The sweep is confined to ``staging/``.

        ``catalog.TitlePageImage`` keeps confirmed title pages under
        ``title-pages/``, and no ScanResult references those, so a
        sweep of the whole of MEDIA_ROOT would delete them all.
        """
        path = write_file(
            media_root, "title-pages/2026/01/02/scan.jpg", age_days=400
        )

        run("--days=30", "--apply")

        assert path.exists()


@pytest.mark.django_db
class TestRowCleanup:
    def test_old_discarded_row_goes_with_its_file(self, media_root):
        path = write_file(media_root, STAGED, age_days=40)
        scan = make_scan(image=STAGED, status="discarded", age_days=40)

        output = run("--days=30", "--apply")

        assert not ScanResult.objects.filter(pk=scan.pk).exists()
        assert not path.exists()
        assert counts(output)["Discarded scans"] == 1

    def test_recent_discarded_row_is_kept(self, media_root):
        scan = make_scan(status="discarded")

        run("--days=30", "--apply")

        assert ScanResult.objects.filter(pk=scan.pk).exists()

    def test_pending_row_is_kept(self, media_root):
        scan = make_scan(status="pending", age_days=40)

        run("--days=30", "--apply")

        assert ScanResult.objects.filter(pk=scan.pk).exists()

    def test_an_old_awaiting_ocr_row_is_kept_with_its_file(self, media_root):
        """Unfinished work is not rejected work.

        A scan nobody confirmed or discarded is a photograph its owner
        never chose to throw away, and no age makes that untrue. The
        sweep answers for discarded scans only.
        """
        path = write_file(media_root, STAGED, age_days=400)
        scan = make_scan(image=STAGED, status="awaiting_ocr", age_days=400)

        run("--days=30", "--apply")

        assert ScanResult.objects.filter(pk=scan.pk).exists()
        assert path.exists()

    def test_missing_file_is_tolerated(self, media_root):
        """A row whose file is already gone still gets deleted.

        This is the state a failed file delete leaves behind, and
        MEDIA_ROOT/staging does not exist at all here.
        """
        scan = make_scan(image=STAGED, status="discarded", age_days=40)

        run("--days=30", "--apply")

        assert not ScanResult.objects.filter(pk=scan.pk).exists()

    def test_deleted_rows_file_is_not_counted_as_an_orphan(self, media_root):
        """A file goes because its row went, not because the row vanished.

        The row is old enough to delete and its file is old enough to
        sweep. An implementation that read the set of referenced files
        after deleting rows would find this file unreferenced and call
        it an orphan; reading that set first means the only thing that
        removes it is the row it belongs to.
        """
        path = write_file(media_root, STAGED, age_days=40)
        make_scan(image=STAGED, status="discarded", age_days=40)

        output = run("--days=30", "--apply")

        assert not path.exists()
        assert counts(output)["Orphaned images"] == 0
        assert counts(output)["Images held by those rows"] == 1


class CutOff(BaseException):
    """The process ending part-way: nothing in the code catches it."""


def files_under(media_root, directory):
    return sorted(
        str(path.relative_to(media_root))
        for path in (media_root / directory).rglob("*")
        if path.is_file()
    )


@pytest.mark.django_db
class TestPhotographsLeftBehind:
    """Adding a record from a title-page scan moves the scan's photograph
    to the record after the record is saved. A request cut off between
    the two leaves a confirmed scan that still holds its photograph, and
    the sweep finishes the move."""

    def confirmed(self, media_root, age_days=0, record=True):
        write_file(media_root, STAGED, age_days=age_days)
        return make_scan(
            image=STAGED,
            status="confirmed",
            age_days=age_days,
            created_record=(
                Record.objects.create(title="Sefer") if record else None
            ),
        )

    def test_the_photograph_moves_to_its_record(self, media_root):
        scan = self.confirmed(media_root)

        output = run("--days=30", "--apply")

        scan.refresh_from_db()
        page = TitlePageImage.objects.get(record=scan.created_record)
        assert page.image.read() == b"not really a jpeg"
        assert not scan.image
        assert not (media_root / STAGED).exists()
        assert counts(output)["Photographs moved to records"] == 1

    def test_a_report_names_the_move_and_makes_none(self, media_root):
        scan = self.confirmed(media_root)

        output = run("--days=30")

        assert STAGED in output
        assert counts(output)["Photographs moved to records"] == 1
        scan.refresh_from_db()
        assert scan.image.name == STAGED
        assert not TitlePageImage.objects.exists()

    def test_a_move_cut_off_before_its_row_is_made_once(self, media_root):
        scan = self.confirmed(media_root)
        with (
            patch.object(TitlePageImage, "save", side_effect=CutOff),
            pytest.raises(CutOff),
        ):
            move_to_record(scan, scan.created_record)
        scan.refresh_from_db()
        assert scan.image.name == STAGED

        run("--days=30", "--apply")

        assert TitlePageImage.objects.count() == 1
        scan.refresh_from_db()
        assert not scan.image

    def test_a_move_cut_off_after_its_row_leaves_an_orphan(self, media_root):
        """The staged file is deleted last, so a cut there leaves a file
        no row names, which goes once it is past the retention period."""
        scan = self.confirmed(media_root)
        with (
            patch.object(FileSystemStorage, "delete", side_effect=CutOff),
            pytest.raises(CutOff),
        ):
            move_to_record(scan, scan.created_record)
        os.utime(media_root / STAGED, (0, 0))

        output = run("--days=30", "--apply")

        assert TitlePageImage.objects.count() == 1
        assert not (media_root / STAGED).exists()
        assert counts(output)["Photographs moved to records"] == 0
        assert counts(output)["Orphaned images"] == 1

    def test_a_move_its_request_finishes_meanwhile_is_passed_over(
        self, media_root
    ):
        """The request that added the record moves the photograph and
        deletes the staged file between the sweep's query and its read
        of the file."""
        self.confirmed(media_root)

        def moved_meanwhile(stale, record):
            move_to_record(ScanResult.objects.get(pk=stale.pk), record)
            raise FileNotFoundError(stale.image.name)

        with patch(
            "ingest.management.commands.cleanup_staging.move_to_record",
            side_effect=moved_meanwhile,
        ):
            output = run("--days=30", "--apply")

        assert TitlePageImage.objects.count() == 1
        assert counts(output)["Errors"] == 0

    def test_a_photograph_whose_record_was_deleted_goes(self, media_root):
        """A deleted record takes its photographs with it; one that had
        not finished moving goes after the retention period."""
        scan = self.confirmed(media_root, age_days=40, record=False)

        output = run("--days=30", "--apply")

        scan.refresh_from_db()
        assert not scan.image
        assert not (media_root / STAGED).exists()
        assert counts(output)["Photographs of deleted records"] == 1

    def test_a_recent_one_whose_record_was_deleted_is_kept(self, media_root):
        scan = self.confirmed(media_root, age_days=1, record=False)

        run("--days=30", "--apply")

        scan.refresh_from_db()
        assert scan.image.name == STAGED
        assert (media_root / STAGED).exists()

    def test_a_photograph_already_missing_is_reported_once(self, media_root):
        scan = self.confirmed(media_root)
        (media_root / STAGED).unlink()

        with pytest.raises(CommandError, match="is missing"):
            run("--days=30", "--apply")

        scan.refresh_from_db()
        assert not scan.image
        assert not TitlePageImage.objects.exists()
        assert files_under(media_root, "title-pages") == []
        run("--days=30", "--apply")


@pytest.mark.django_db
class TestDryRun:
    def test_report_is_the_default_and_changes_nothing(self, media_root):
        orphan = write_file(media_root, STAGED, age_days=40)
        kept = write_file(media_root, "staging/2026/09/01/keep.jpg")
        discarded = make_scan(status="discarded", age_days=40)
        awaiting = make_scan(
            image="staging/2026/09/01/keep.jpg",
            status="awaiting_ocr",
            age_days=8,
        )

        output = run("--days=30")

        assert orphan.exists()
        assert kept.exists()
        assert ScanResult.objects.filter(pk=discarded.pk).exists()
        assert ScanResult.objects.filter(pk=awaiting.pk).exists()

        assert "REPORT ONLY" in output
        assert "--apply" in output
        summary = counts(output)
        assert summary["Discarded scans"] == 1
        assert summary["Orphaned images"] == 1


@pytest.mark.django_db
class TestRetentionSetting:
    def test_the_period_is_the_setting(self, media_root, settings):
        settings.STAGING_RETENTION_DAYS = 10
        old = write_file(media_root, STAGED, age_days=11)
        recent = write_file(
            media_root, "staging/2026/09/01/recent.jpg", age_days=9
        )

        run("--apply")

        assert not old.exists()
        assert recent.exists()

    def test_days_replaces_the_setting_for_one_run(self, media_root, settings):
        settings.STAGING_RETENTION_DAYS = 10
        path = write_file(media_root, STAGED, age_days=11)

        run("--days=30", "--apply")

        assert path.exists()

    def test_the_queue_states_the_period_the_sweep_uses(
        self, media_root, settings
    ):
        settings.STAGING_RETENTION_DAYS = 12
        user = User.objects.create_user(username="cataloger")
        ScanResult.objects.create(
            scan_type="isbn", isbn="9780131103627", scanned_by=user
        )
        client = Client()
        client.force_login(user)

        page = client.get("/ingest/queue/").content.decode()

        assert "deleted 12 days later" in page
        discarded = make_scan(status="discarded", age_days=13)
        kept = make_scan(status="discarded", age_days=11)
        run("--apply")
        assert not ScanResult.objects.filter(pk=discarded.pk).exists()
        assert ScanResult.objects.filter(pk=kept.pk).exists()


_READ_RETENTION = """
import django
from django.conf import settings
django.setup()
print(settings.STAGING_RETENTION_DAYS)
"""


def read_retention(value):
    """Read STAGING_RETENTION_DAYS in a fresh interpreter, where
    settings.py parses it at import. An empty value stands for an
    unset one: python-dotenv does not replace a variable already set,
    so the developer's .env cannot supply one.
    """
    return subprocess.run(
        [sys.executable, "-c", _READ_RETENTION],
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "otzar.settings",
            "STAGING_RETENTION_DAYS": value,
        },
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        check=False,
    )


@pytest.mark.parametrize(("value", "days"), [("", "30"), (" 7 ", "7")])
def test_the_retention_period_is_read_from_the_environment(value, days):
    result = read_retention(value)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == days


@pytest.mark.parametrize("value", ["0", "thirty"])
def test_a_period_that_is_not_whole_days_is_refused(value):
    result = read_retention(value)

    assert result.returncode != 0
    assert "STAGING_RETENTION_DAYS" in result.stderr


@pytest.mark.django_db
class TestPing:
    def test_an_applied_sweep_pings_success(self, media_root, settings):
        settings.STAGING_SWEEP_PING_URL = PING
        with (
            patch("otzar.pings.httpx.get") as get,
            patch("otzar.pings.httpx.post") as post,
        ):
            run("--apply")

        get.assert_called_once_with(PING, timeout=10)
        post.assert_not_called()

    def test_a_report_never_pings(self, media_root, settings):
        settings.STAGING_SWEEP_PING_URL = PING
        write_file(media_root, STAGED, age_days=40)
        with (
            patch("otzar.pings.httpx.get") as get,
            patch("otzar.pings.httpx.post") as post,
        ):
            run()

        get.assert_not_called()
        post.assert_not_called()

    def test_without_a_ping_url_nothing_is_requested(self, media_root):
        with (
            patch("otzar.pings.httpx.get") as get,
            patch("otzar.pings.httpx.post") as post,
        ):
            run("--apply")

        get.assert_not_called()
        post.assert_not_called()

    def test_a_file_that_cannot_be_deleted_fails_the_sweep(
        self, media_root, settings
    ):
        settings.STAGING_SWEEP_PING_URL = PING
        write_file(media_root, STAGED, age_days=40)
        with (
            patch.object(
                FileSystemStorage, "delete", side_effect=OSError("denied")
            ),
            patch("otzar.pings.httpx.get") as get,
            patch("otzar.pings.httpx.post") as post,
            pytest.raises(CommandError, match="could not delete"),
        ):
            run("--apply")

        get.assert_not_called()
        assert post.call_args.args == (PING + "/fail",)
        assert b"denied" in post.call_args.kwargs["content"]

    def test_a_sweep_that_cannot_run_fails(self, media_root, settings):
        settings.STAGING_SWEEP_PING_URL = PING
        with (
            patch.object(
                FileSystemStorage,
                "listdir",
                side_effect=RuntimeError("listing refused"),
            ),
            patch("otzar.pings.httpx.post") as post,
            pytest.raises(CommandError, match="sweep failed"),
        ):
            run("--apply")

        assert post.call_args.args == (PING + "/fail",)

    def test_an_unreachable_ping_url_is_a_failure(self, media_root, settings):
        settings.STAGING_SWEEP_PING_URL = PING
        with (
            patch(
                "otzar.pings.httpx.get",
                side_effect=httpx.ConnectError("refused"),
            ),
            pytest.raises(CommandError, match="staging sweep ping failed"),
        ):
            run("--apply")
