"""Take the daily database snapshot and test-restore the replica.

Run once a day by the host's scheduler, and by the deploy before it
replaces the image. It does three things and reports on each:

1. Checks that the disk holding the database has at least
   ``DISK_FREE_MIN_MB`` free. A disk that fills stops every write the
   site makes, and nothing else on the instance watches for it.
2. Copies the database with SQLite's online backup API, gzips it and
   uploads it to the backup bucket with a manifest, as laid out in
   ``catalog.backups``.
3. Checks that the replica works: it writes one row, waits for
   Litestream to upload a new object under ``LITESTREAM_REPLICA_PATH``,
   then restores the replica to a scratch file and checks that the copy
   holds that row and passes SQLite's integrity check. Skipped unless
   ``LITESTREAM_MODE`` is ``replicate``.

All three run even when one fails, so one failure does not hide the
state of the others. When ``BACKUP_PING_URL`` is set, the command
requests it after a run where all three succeeded, and requests it with
``/fail`` appended, carrying the errors, after any failure. The service
behind the URL alerts when the success ping is late, which covers a
scheduler that stopped running the command as well as a failed run.
``--no-ping`` leaves that out, for a run the scheduler did not start: its
success would hide that the daily runs had stopped. Any failure also
exits non-zero.
"""

import httpx
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from catalog import backups
from otzar.pings import ping


class Command(BaseCommand):
    help = (
        "Upload a dated database snapshot to the backup bucket and "
        "test-restore the Litestream replica."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--replica-timeout",
            type=float,
            default=60.0,
            help=(
                "Seconds to wait for Litestream to upload a new write "
                "(default 60)."
            ),
        )
        parser.add_argument(
            "--restore-timeout",
            type=float,
            default=300.0,
            help="Seconds to allow the test restore (default 300).",
        )
        parser.add_argument(
            "--no-ping",
            action="store_true",
            help="Do not request BACKUP_PING_URL, for a run by hand.",
        )

    def handle(self, *args, **options):
        bucket = settings.AWS_S3_BACKUP_BUCKET
        errors = []

        directory = backups.database_path().parent
        free = backups.free_megabytes(directory)
        floor = settings.DISK_FREE_MIN_MB
        if free < floor:
            errors.append(
                f"disk: {free} MB free on the disk holding {directory}, "
                f"under DISK_FREE_MIN_MB ({floor})"
            )
        else:
            self.stdout.write(f"disk: {free} MB free")

        if not bucket:
            errors.append("AWS_S3_BACKUP_BUCKET is not set")
        else:
            client = backups.s3_client()
            # Both handlers catch everything: a failure of any kind has
            # to reach the ping, which is how a person hears of it.
            try:
                snapshot = backups.take_snapshot(client, bucket)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"snapshot failed: {exc}")
            else:
                m = snapshot.manifest
                self.stdout.write(
                    f"snapshot s3://{bucket}/{snapshot.key}: "
                    f"{m['record_count']} records, {m['bytes']} bytes, "
                    f"commit {m['commit'] or 'unknown'}"
                )

            if settings.LITESTREAM_MODE != "replicate":
                self.stdout.write(
                    "replication check skipped: LITESTREAM_MODE is "
                    f"{settings.LITESTREAM_MODE}"
                )
            else:
                path = settings.LITESTREAM_REPLICA_PATH
                try:
                    written_at = backups.check_replication(
                        client,
                        bucket,
                        path,
                        timeout=options["replica_timeout"],
                    )
                    self.stdout.write(
                        f"replication: s3://{bucket}/{path}/ received "
                        "a new write"
                    )
                    count = backups.verify_restore(
                        path,
                        written_at,
                        timeout=options["restore_timeout"],
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"replication check failed: {exc}")
                else:
                    self.stdout.write(
                        f"test restore: {count} records, integrity ok, "
                        "holds the new write"
                    )

        if not options["no_ping"]:
            self._ping(errors)
        if errors:
            raise CommandError("; ".join(errors))

    def _ping(self, errors):
        url = settings.BACKUP_PING_URL
        if not url:
            return
        try:
            ping(url, errors)
        except httpx.HTTPError as exc:
            # The check behind the URL alerts on a missing success ping
            # by itself, so this is reported rather than retried.
            self.stderr.write(f"backup ping failed: {exc}")
            if not errors:
                raise CommandError(f"backup ping failed: {exc}") from exc
