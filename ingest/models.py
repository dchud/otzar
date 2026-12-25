import os
import secrets
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY
from django.db import models, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.text import get_text_list

from catalog.models import Record

JPEG_SUFFIXES = {".jpg", ".jpeg"}

# How long a scan may claim to be running OCR before other devices
# stop believing it. Extraction takes 5-9 seconds against a title
# page; the margin is for a slow model, not a crashed one.
OCR_LEASE_TIMEOUT = timedelta(minutes=2)

# Ceiling on OCR calls per day used when OCR_DAILY_CALL_CAP is not set
# in the environment. The account has one Anthropic API key and one
# bill, so the cap is a single number shared by every user rather than
# a per-user allowance. High enough that a normal cataloging session
# never approaches it; low enough that a retry loop left running
# overnight cannot spend without bound.
DEFAULT_DAILY_OCR_CALL_CAP = 500

# What follows the name of a catalog that a search could not reach and
# did not ask, as the search's progress words it too.
NOT_ASKED = " (not asked, because it did not answer in the last five minutes)"


def staging_image_path(instance, filename):
    """Build a storage path that no other upload can land on.

    Phone captures arrive named image.jpg every time, and discarding a
    scan deletes the stored file, which frees that name for the next
    upload. A path derived from the uploaded filename therefore puts a
    retake on the same URL as the photo it replaced, and any browser
    holding that URL keeps painting the old image. A random stem gives
    every upload its own URL for as long as the file exists.

    The suffix is normalized because staged images are always JPEG
    while their uploaded names are not. The capture form re-encodes
    every image it can decode and keeps the original filename, so a
    photo picked from an iOS library arrives as JPEG bytes under a
    .heic name and a screenshot arrives as JPEG bytes under .png. What
    the form cannot decode it submits unchanged, and only when the file
    is already JPEG. A name kept as given would therefore describe the
    wrong format, and the file is served with a content type derived
    from it.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in JPEG_SUFFIXES:
        suffix = ".jpg"
    return f"staging/{timezone.now():%Y/%m/%d}/{uuid4().hex}{suffix}"


class ScanResult(models.Model):
    """A pending scan result awaiting review.

    Status lifecycle:
      awaiting_ocr  Image saved, OCR not yet run (OCR scans only).
      pending       Candidates ready, awaiting record selection.
      confirmed     Record created from a selected candidate.
      discarded     Rejected by user. Its image goes at once from the
                    title page screen, and otherwise with the row, when
                    ``cleanup_staging`` removes it.

    ``ocr_started_at`` is a lease, not a status. Two devices share a
    scan, and the spinner htmx puts on a button lives only in the
    browser that clicked it, so the other device polled, saw
    ``awaiting_ocr``, and offered a Run OCR button that would spend a
    second vision call on the same image. A lease is the shared state
    both devices can read. It expires rather than being cleared,
    because a process that dies mid-call (a restart, a dropped
    connection) runs no cleanup, and a status value set the same way
    would strand the row with no way back.
    """

    STATUS_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("awaiting_ocr", "Awaiting OCR"),
        ("pending", "Pending"),
        ("confirmed", "Confirmed"),
        ("discarded", "Discarded"),
    ]

    SCAN_TYPE_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("isbn", "ISBN/Barcode"),
        ("ocr", "Title Page OCR"),
    ]

    # The statuses of a scan somebody can still add or discard.
    OPEN = ("awaiting_ocr", "pending")

    scan_type = models.CharField(max_length=10, choices=SCAN_TYPE_CHOICES)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="pending"
    )
    isbn = models.CharField(max_length=20, blank=True)
    image = models.ImageField(upload_to=staging_image_path, blank=True)
    ocr_output = models.JSONField(null=True, blank=True)
    ocr_started_at = models.DateTimeField(null=True, blank=True)
    candidate_records = models.JSONField(default=list, blank=True)
    unanswered = models.JSONField(
        default=list,
        blank=True,
        help_text="The catalogs the last search could not reach, by code.",
    )
    not_asked = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Those of the unanswered catalogs that the last search did not "
            "ask, because they did not answer in the last five minutes, by code."
        ),
    )
    selected_candidate_index = models.IntegerField(null=True, blank=True)
    created_record = models.ForeignKey(
        "catalog.Record",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scan_results",
    )
    scanned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="scan_results",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at"]

    @classmethod
    def queue_count(cls):
        """How many scans wait in the review queue.

        Every cataloger sees the same queue, so the count is not scoped
        to one user.
        """
        return cls.objects.filter(status="pending").count()

    @property
    def ocr_is_running(self):
        """True while a live OCR lease is held on this scan.

        A lease older than ``OCR_LEASE_TIMEOUT`` is treated as dead:
        the run that took it cannot report back, and the alternative is
        a card no device can ever act on again.
        """
        if self.ocr_started_at is None:
            return False
        return timezone.now() - self.ocr_started_at < OCR_LEASE_TIMEOUT

    @property
    def unanswered_catalogs(self):
        """The catalogs the last search could not reach, for a sentence:
        "the National Library of Israel or the Library of Congress". One
        it did not ask says why: "the Library of Congress (not asked,
        because it did not answer in the last five minutes)"."""
        names = dict(Record._meta.get_field("source_catalog").choices)
        return get_text_list(
            [
                f"the {names.get(code, code)}"
                + (NOT_ASKED if code in self.not_asked else "")
                for code in self.unanswered
            ]
        )

    def __str__(self):
        label = self.isbn if self.scan_type == "isbn" else "title page"
        return f"{self.scan_type} scan: {label} ({self.status})"


class APIUsageLog(models.Model):
    """Log of API calls for cost monitoring.

    One row per call that was, or may have been, charged for. The row is
    written before the call, so that the daily cap counts calls under
    way, and filled in when the answer arrives. A call that was refused
    or never got through spent nothing, and its row is removed. One the
    app stopped waiting for may have been answered and charged all the
    same: its row stays, with no model and no tokens.
    """

    api = models.CharField(max_length=50)
    model = models.CharField(max_length=100, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="api_usage",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    produced_reading = models.BooleanField(default=False)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at"]

    def __str__(self):
        return f"{self.api} ({self.created_at:%Y-%m-%d %H:%M})"

    @classmethod
    def daily_cap(cls):
        """The configured ceiling on OCR calls per day.

        Read from the environment on every call rather than cached, the
        same way ``ingest.ocr`` reads ``CLAUDE_MODEL`` and
        ``ANTHROPIC_API_KEY`` -- a changed value takes effect without a
        restart, and a test can override it per case with
        ``monkeypatch.setenv``.
        """
        return int(
            os.environ.get("OCR_DAILY_CALL_CAP") or DEFAULT_DAILY_OCR_CALL_CAP
        )

    @classmethod
    def calls_today(cls):
        """Count of OCR calls logged since midnight in ``TIME_ZONE``.

        Counts every logged OCR row regardless of which user made the
        call or whether it produced a reading -- the cap it feeds bounds
        total daily spend across the whole app, not any one user's
        usage, and a call that reached the model and came back empty
        cost the same as one that came back with a title.
        """
        since = timezone.localtime().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return cls.objects.filter(api="ocr", created_at__gte=since).count()

    @classmethod
    def reserve(cls, user):
        """Count an OCR call about to be made. None when today's are used up.

        The transaction holds the write lock from its start, so of two
        requests for the day's last call, the second counts the first.
        """
        with transaction.atomic():
            if cls.calls_today() >= cls.daily_cap():
                return None
            return cls.objects.create(api="ocr", user=user)

    def record_usage(self, usage, produced_reading):
        """Fill in what the call cost, as ``ingest.ocr`` reports it."""
        self.model = usage["model"]
        self.input_tokens = usage["input_tokens"]
        self.output_tokens = usage["output_tokens"]
        self.produced_reading = produced_reading
        self.save()


def _new_token():
    return secrets.token_urlsafe(32)


class HandEntry(models.Model):
    """The record a hand-entry form added, under the token the form
    carried.

    Each empty form is given a new token. Sent a second time -- a second
    press of its button, or Back and send again -- it carries the same
    one, and leads to the record it added instead of making another.

    The token is looked up and the record saved in one transaction,
    which takes the write lock at its start, so of two posts of one form
    arriving together the second finds the record the first saved. The
    token is unique as well, so that nothing else can let two through.
    """

    token = models.CharField(max_length=64, unique=True)
    record = models.OneToOneField(
        "catalog.Record", on_delete=models.CASCADE, related_name="+"
    )

    def __str__(self):
        return f"Entered by hand: {self.record}"

    @staticmethod
    def new_token():
        return _new_token()

    @classmethod
    def record_for(cls, token):
        """The record the form with *token* added, or None."""
        entry = (
            cls.objects.select_related("record").filter(token=token).first()
        )
        return entry.record if entry else None


class PhoneLink(models.Model):
    """A link that signs a phone in as the person showing it.

    It works once, for a few minutes, and only while the session that
    made it is signed in: logging out on the computer, or changing the
    password, cancels it.
    """

    LIFETIME = timedelta(minutes=5)

    token = models.CharField(max_length=64, unique=True, default=_new_token)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="phone_links",
    )
    target = models.CharField(max_length=10)
    session_key = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Phone link for {self.user} ({self.created_at:%Y-%m-%d %H:%M})"

    @classmethod
    def make(cls, request, target):
        """A new link for whoever made *request*, clearing away old ones."""
        cls.objects.filter(
            created_at__lte=timezone.now() - cls.LIFETIME
        ).delete()
        return cls.objects.create(
            user=request.user,
            target=target,
            session_key=request.session.session_key,
        )

    @classmethod
    def take(cls, token):
        """Use up the link with *token*. None when it does not work.

        Deleting the row is what uses it up, so of two devices opening
        one link, the database lets only the first in.
        """
        link = (
            cls.objects.select_related("user")
            .filter(token=token, created_at__gt=timezone.now() - cls.LIFETIME)
            .first()
        )
        if link is None:
            return None
        taken, _ = cls.objects.filter(pk=link.pk).delete()
        return link if taken and link._is_still_good() else None

    def _is_still_good(self):
        """The session that made the link is signed in, as its user, with
        the password they have now."""
        session = import_module(settings.SESSION_ENGINE).SessionStore(
            self.session_key
        )
        return (
            self.user.is_active
            and session.get(SESSION_KEY) == str(self.user_id)
            and constant_time_compare(
                session.get(HASH_SESSION_KEY, ""),
                self.user.get_session_auth_hash(),
            )
        )
