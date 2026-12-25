"""Management command to reclaim staging storage.

Three things accumulate in the staging area and nothing else removes
them:

- ``discarded`` scans, whose rows stay so the queue can tell a rejected
  scan from one never taken;
- image files no row references, which is what deleting a ScanResult
  through the ORM leaves behind -- Django does not delete the file;
- the photographs of confirmed scans that did not finish moving to the
  record they identified, because the request that added the record
  was cut off (see ``ingest.photographs.move_to_record``). The sweep
  moves each to its record. One whose record has been deleted since
  goes, as the record's own photographs did, once the scan is older
  than the retention period.

A scan awaiting OCR is left alone however long it has sat there. It is
unfinished work rather than rejected work: somebody photographed a book
and did not come back to it, and the difference between that and a scan
they discarded is the whole reason the two statuses exist. Reclaiming
the space is not worth deleting a photograph its owner never chose to
throw away.

Staged images live under ``staging/`` in the default storage, which is
``MEDIA_ROOT`` locally and the media bucket when one is configured:
``ScanResult.image``
is written by ``staging_image_path``, which returns
``staging/YYYY/MM/DD/<random>.jpg``. Nothing else writes there.
``catalog.TitlePageImage`` keeps confirmed title pages under
``title-pages/``, outside the swept tree, so the sweep never sees them.

Everything here goes through the storage API -- listing, ageing and
deleting -- so the sweep behaves the same on both backends. A walk of
``MEDIA_ROOT`` would find nothing on S3 and report a clean sweep.

The command reports what it would delete or move and writes nothing
unless ``--apply`` is passed, because none of these deletions can be
undone.
The retention period is ``STAGING_RETENTION_DAYS``; ``--days`` replaces
it for one run.

The host runs it daily with ``--apply``. A file whose age cannot be
read or that cannot be deleted is reported and passed over, and the
sweep goes on to the rest; the run then counts as failed, as does a
sweep that cannot run at all. A failed run exits non-zero, and when
``STAGING_SWEEP_PING_URL`` is set an applied run requests it after a
clean sweep and requests it with ``/fail`` appended, carrying the
errors, after a failed one. A report-only run never pings, since it
would say a sweep happened when none did.
"""

from datetime import timedelta

import httpx
from botocore.exceptions import ClientError
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ingest.models import ScanResult
from ingest.photographs import move_to_record
from otzar.pings import ping

# The one directory in the default storage that staged images land in.
STAGING_DIR = "staging"

# The width of the summary's labels.
LABEL = 33


def referenced_image_names():
    """Return the storage name of every image a ScanResult holds.

    Read once, before anything is deleted. An orphan is a file that no
    row referenced when the run started, so a file cannot become one
    part-way through a run by having its row deleted a moment earlier.
    """
    return {
        name
        for name in ScanResult.objects.values_list("image", flat=True)
        if name
    }


def is_missing(exc):
    """Whether *exc* says the file is not there: FileSystemStorage
    raises FileNotFoundError, and S3 answers 404."""
    if isinstance(exc, ClientError):
        return (
            exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            == 404
        )
    return isinstance(exc, FileNotFoundError)


def staging_files(storage=None):
    """Yield the storage name of each file under ``staging/``.

    The name is the form ``ScanResult.image`` holds, so the two can be
    compared directly. Sorted within each directory for a stable
    report.
    """
    yield from _walk(storage or default_storage, STAGING_DIR)


def _walk(storage, directory):
    try:
        directories, files = storage.listdir(directory)
    except FileNotFoundError:
        # FileSystemStorage before anything has been staged. S3 has no
        # directories to be missing and returns empty lists instead.
        return
    for name in sorted(files):
        yield f"{directory}/{name}"
    for name in sorted(directories):
        yield from _walk(storage, f"{directory}/{name}")


class Command(BaseCommand):
    help = (
        "Delete old discarded scans and orphaned staging images, and "
        "finish moving confirmed scans' photographs to their records. "
        "Reports what it would do; pass --apply to do it."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=settings.STAGING_RETENTION_DAYS,
            help=(
                "Retention period in days for discarded scans and "
                "orphaned images (default: STAGING_RETENTION_DAYS, "
                f"{settings.STAGING_RETENTION_DAYS})."
            ),
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Delete. Without it nothing is removed.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        now = timezone.now()
        cutoff = now - timedelta(days=options["days"])

        if not apply_changes:
            self.stdout.write("REPORT ONLY — nothing will be deleted.\n")

        errors = []
        # Catches everything: a failure of any kind has to reach the
        # ping, which is how a person hears of it.
        try:
            self._sweep(cutoff, apply_changes, errors)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"sweep failed: {exc}")

        if apply_changes:
            self._ping(errors)
        if errors:
            raise CommandError("; ".join(errors))

    def _sweep(self, cutoff, apply_changes, errors):
        # Before any row goes. See referenced_image_names.
        referenced = referenced_image_names()

        discarded, discarded_files = self._delete_rows(
            "discarded",
            ScanResult.objects.filter(
                status="discarded", updated_at__lt=cutoff
            ),
            apply_changes,
            errors,
        )
        moved, unowned = self._finish_moves(cutoff, apply_changes, errors)
        orphans = self._delete_orphans(
            referenced, cutoff, apply_changes, errors
        )

        total = discarded + unowned + orphans
        self.stdout.write("\n--- Summary ---")
        for label, count in (
            ("Discarded scans", discarded),
            ("Images held by those rows", discarded_files),
            ("Photographs moved to records", moved),
            ("Photographs of deleted records", unowned),
            ("Orphaned images", orphans),
            ("Errors", len(errors)),
        ):
            self.stdout.write(f"{label + ':':<{LABEL}}{count}")

        if not apply_changes:
            if total or moved:
                self.stdout.write("\nRe-run with --apply to make the changes.")
            return
        done = f"{total} item(s) removed, {moved} photograph(s) moved."
        if errors:
            self.stdout.write(
                self.style.ERROR(
                    f"\nCleanup finished with {len(errors)} error(s): {done}"
                )
            )
            return
        self.stdout.write(self.style.SUCCESS(f"\nCleanup complete: {done}"))

    def _ping(self, errors):
        url = settings.STAGING_SWEEP_PING_URL
        if not url:
            return
        try:
            ping(url, errors)
        except httpx.HTTPError as exc:
            # The check behind the URL alerts on a missing success ping
            # by itself, so this is reported rather than retried.
            self.stderr.write(f"staging sweep ping failed: {exc}")
            if not errors:
                raise CommandError(
                    f"staging sweep ping failed: {exc}"
                ) from exc

    def _delete_rows(self, label, queryset, apply_changes, errors):
        """Delete *queryset* and its files, returning ``(rows, files)``.

        The file goes first and explicitly, because deleting the row
        through the ORM leaves it on disk. A file whose delete fails, for
        any reason, is added to *errors* and left; the row still goes,
        and the next run sweeps the file as an orphan once nothing
        references it.
        """
        rows = 0
        files = 0

        for scan in queryset:
            name = scan.image.name
            self.stdout.write(
                f"  {label} scan {scan.pk} ({name or 'no image'})"
            )
            rows += 1
            if not apply_changes:
                files += bool(name)
                continue
            if name:
                try:
                    scan.image.delete(save=False)
                except Exception as exc:  # noqa: BLE001
                    self._error(errors, f"could not delete {name}: {exc}")
                else:
                    files += 1
            scan.delete()

        return rows, files

    def _finish_moves(self, cutoff, apply_changes, errors):
        """Move what confirmed scans still hold to their records.

        Returns ``(moved, deleted)``: the photographs moved, and those
        deleted because their record had been deleted. A scan the
        request that confirmed it moves meanwhile is passed over. A
        photograph whose file is missing cannot be moved; the scan stops
        naming it, and the run reports it once.
        """
        moved = deleted = 0
        scans = (
            ScanResult.objects.filter(scan_type="ocr", status="confirmed")
            .exclude(image="")
            .select_related("created_record")
        )
        for scan in scans:
            name = scan.image.name
            record = scan.created_record
            if record is None:
                if scan.updated_at >= cutoff:
                    continue
                self.stdout.write(
                    f"  photograph of scan {scan.pk}, whose record was "
                    f"deleted ({name})"
                )
                if not apply_changes:
                    deleted += 1
                    continue
                # The row lets go first: a cut between the two leaves an
                # orphan, which the orphan sweep removes.
                ScanResult.objects.filter(pk=scan.pk, image=name).update(
                    image=""
                )
                try:
                    scan.image.storage.delete(name)
                except Exception as exc:  # noqa: BLE001
                    self._error(errors, f"could not delete {name}: {exc}")
                else:
                    deleted += 1
                continue

            self.stdout.write(
                f"  photograph of scan {scan.pk} to record "
                f"{record.record_id} ({name})"
            )
            if not apply_changes:
                moved += 1
                continue
            try:
                moved += move_to_record(scan, record)
            except Exception as exc:  # noqa: BLE001
                if not is_missing(exc):
                    self._error(
                        errors,
                        f"could not move {name} to record "
                        f"{record.record_id}: {exc}",
                    )
                elif ScanResult.objects.filter(pk=scan.pk, image=name).update(
                    image=""
                ):
                    self._error(
                        errors,
                        f"{name}, the photograph of scan {scan.pk}, is "
                        "missing; the scan no longer names it",
                    )
        return moved, deleted

    def _delete_orphans(self, referenced, cutoff, apply_changes, errors):
        """Delete staged files no row references, returning the count.

        Age is the file's modification time rather than a row's
        timestamp, because an orphan has no row to ask. A file that has
        gone since the listing is passed over; one whose age cannot be
        read, or that cannot be deleted, for any other reason is added
        to *errors* and left for the next run.
        """
        storage = default_storage
        removed = 0

        for name in staging_files(storage):
            if name in referenced:
                continue
            try:
                if storage.get_modified_time(name) >= cutoff:
                    continue
            except Exception as exc:  # noqa: BLE001
                if not is_missing(exc):
                    self._error(
                        errors, f"could not read the age of {name}: {exc}"
                    )
                continue
            self.stdout.write(f"  orphan {name}")
            if not apply_changes:
                removed += 1
                continue
            try:
                storage.delete(name)
            except Exception as exc:  # noqa: BLE001
                self._error(errors, f"could not delete {name}: {exc}")
            else:
                removed += 1

        return removed

    def _error(self, errors, message):
        self.stderr.write(f"    {message}")
        errors.append(message)
