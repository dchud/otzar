"""Checking a title page photograph before it is stored.

The upload form makes every photograph a JPEG of at most 1,500 pixels a
side, but that happens in the browser, so nothing can be taken from it
here. What is stored is shown to other people and sent to be read, and
has to be the picture it says it is.
"""

from django.core.files.base import ContentFile
from PIL import Image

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
