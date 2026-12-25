"""Checking a title page photograph before it is stored, and moving it
to the record it identified.

The upload form makes every photograph a JPEG of at most 1,500 pixels a
side, but that happens in the browser, so nothing can be taken from it
here. What is stored is shown to other people and sent to be read, and
has to be the picture it says it is.
"""

import logging
import os

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from PIL import Image

from catalog.models import TitlePageImage
from ingest.models import ScanResult

logger = logging.getLogger(__name__)

# The largest image the Messages API reads: 10 MB once encoded as
# base64, which adds a third, and 8,000 pixels a side.
MAX_BYTES = 7_500_000
MAX_SIDE = 8000


class PhotographRefused(Exception):
    """Why an upload is not kept, in a sentence to show the person."""


_TOO_LARGE = "This photograph is too large. Take it at a lower resolution."
_NOT_A_JPEG = (
    "This file is not a JPEG photograph, or it is damaged. "
    "Take the photo again, or choose a JPEG."
)


def checked(upload):
    """*upload* as a JPEG file ready to store, or ``PhotographRefused``.

    The file returned has a name and no content type of its own, so the
    storage takes the type from the name rather than from what the
    uploader called it.
    """
    if upload.size > MAX_BYTES:
        raise PhotographRefused(_TOO_LARGE)
    try:
        with Image.open(upload, formats=["JPEG"]) as image:
            if max(image.size) > MAX_SIDE:
                raise PhotographRefused(_TOO_LARGE)
            # Decoding the whole file finds one that is cut short.
            # Drafted to an eighth of the size, it takes little memory.
            image.draft("RGB", (1, 1))
            image.load()
    except Image.DecompressionBombError:
        raise PhotographRefused(_TOO_LARGE) from None
    except (OSError, SyntaxError, ValueError):
        raise PhotographRefused(_NOT_A_JPEG) from None
    upload.seek(0)
    return ContentFile(upload.read(), name="title-page.jpg")


def move_to_record(scan, record):
    """Make *scan*'s staged photograph one of *record*'s title pages.

    The photograph is what identified this particular copy, so it moves
    with the record it produced rather than staying behind under
    ``staging/``. It moves through the storage API, in three steps:

    1. the record's copy is written under ``title-pages/``;
    2. one transaction saves the ``TitlePageImage`` naming it and clears
       the scan's ``image``;
    3. the staged file is deleted.

    A request cut off at any point leaves a state the staging sweep
    finishes. Before the transaction commits, the scan still holds its
    photograph, and the sweep moves it again; a copy the cut-off
    attempt wrote stays under ``title-pages/``, outside the swept tree,
    with no row naming it. After, no row names the staged file, and the
    sweep deletes it as an orphan. No row is left naming a file that is
    missing, and a record never gets the same photograph twice.

    Returns False, keeping nothing, when the scan no longer holds the
    photograph because another run moved it meanwhile. Raises what the
    storage raises before the transaction commits. The move is done
    once it has, so a staged file that cannot be deleted after it is
    logged and left to the sweep.
    """
    name = scan.image.name
    storage = scan.image.storage
    with scan.image.open("rb") as fh:
        data = fh.read()
    page = TitlePageImage(record=record, staged=False)
    page.image.save(os.path.basename(name), ContentFile(data), save=False)
    with transaction.atomic():
        released = ScanResult.objects.filter(pk=scan.pk, image=name).update(
            image="", updated_at=timezone.now()
        )
        if released:
            page.save()
    if not released:
        storage.delete(page.image.name)
        return False
    scan.image = None
    try:
        storage.delete(name)
    except Exception:
        logger.exception("Could not delete %s, moved to %s", name, record)
    return True
