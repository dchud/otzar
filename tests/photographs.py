"""Photographs for tests: real JPEG files, small enough to make freely."""

import io

from PIL import Image


def jpeg_bytes(color="white", size=(40, 60)):
    """A JPEG of one color, so two photographs can be told apart."""
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="JPEG")
    return out.getvalue()


def photograph(name="test.jpg", color="white"):
    """A JPEG as a file to upload."""
    image = io.BytesIO(jpeg_bytes(color))
    image.name = name
    return image
