"""Print how old the newest backups in the backup bucket are, and who
would be told of a failure.

First the free space on the disk holding the database, and whether
each scheduled job's check URL is set, without the URL itself: an
unset one means a failed run is recorded only on the instance. Then
the newest object under ``LITESTREAM_REPLICA_PATH``, which is the last
change Litestream uploaded, and the snapshot that
``snapshots/latest.json`` names. Litestream uploads only when the
database changes, so an old replica object on a day nobody catalogs is
not a fault; ``snapshot_db`` is the check that replication works. This
command reads and reports, and fails only when it cannot read the
bucket.
"""

from datetime import UTC, datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.timesince import timesince

from catalog import backups
from otzar.checks import PINGED_JOBS


def describe(moment: datetime, now: datetime) -> str:
    """``2026-09-24T12:00:00Z, 2 hours ago``, in UTC like the keys."""
    stamp = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    age = timesince(moment, now).replace("\xa0", " ")
    return f"{stamp}, {age} ago"


class Command(BaseCommand):
    help = "Print the age of the newest replica object and snapshot."

    def handle(self, *args, **options):
        free = backups.free_megabytes(backups.database_path().parent)
        self.stdout.write(
            f"disk: {free} MB free (snapshot_db fails under "
            f"{settings.DISK_FREE_MIN_MB})"
        )
        for name, job, _ in PINGED_JOBS:
            if getattr(settings, name):
                self.stdout.write(f"{name}: set")
            else:
                self.stdout.write(
                    f"{name}: not set, so a failure of {job} is "
                    "recorded only in the instance's journal"
                )

        bucket = settings.AWS_S3_BACKUP_BUCKET
        if not bucket:
            raise CommandError("AWS_S3_BACKUP_BUCKET is not set")
        client = backups.s3_client()
        now = timezone.now()

        if settings.LITESTREAM_MODE != "replicate":
            self.stdout.write(
                "replica: not replicating (LITESTREAM_MODE is "
                f"{settings.LITESTREAM_MODE})"
            )
        else:
            prefix = settings.LITESTREAM_REPLICA_PATH + "/"
            where = f"replica s3://{bucket}/{prefix}"
            newest = backups.newest_object(client, bucket, prefix)
            if newest is None:
                self.stdout.write(f"{where}: no objects")
            else:
                when = describe(newest["LastModified"], now)
                self.stdout.write(
                    f"{where}: newest object {newest['Key']}, {when}"
                )

        manifest = backups.latest_manifest(client, bucket)
        if manifest is None:
            self.stdout.write(
                f"snapshot: no s3://{bucket}/{backups.LATEST_KEY}"
            )
        else:
            taken = datetime.fromisoformat(manifest["created_at"])
            self.stdout.write(
                f"snapshot s3://{bucket}/{manifest['key']}: "
                f"taken {describe(taken, now)}, "
                f"{manifest['record_count']} records"
            )
