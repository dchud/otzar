"""What the server keeps of an uploaded title page."""

from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from ingest import photographs
from ingest.models import ScanResult
from ingest.photographs import PhotographRefused, checked
from tests.photographs import jpeg_bytes


def _upload(content, name="page.jpg", content_type="image/jpeg"):
    return SimpleUploadedFile(name, content, content_type)


def _png():
    import io

    out = io.BytesIO()
    Image.new("RGB", (40, 60)).save(out, format="PNG")
    return out.getvalue()


def test_a_jpeg_is_kept_as_it_came():
    content = jpeg_bytes()
    assert checked(_upload(content)).read() == content


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"<html><script>alert(1)</script></html>",
        _png(),
        jpeg_bytes(size=(400, 600))[:600],
    ],
    ids=["empty", "html", "png", "cut short"],
)
def test_anything_but_a_whole_jpeg_is_refused(content):
    with pytest.raises(PhotographRefused, match="not a JPEG"):
        checked(_upload(content))


def test_a_jpeg_too_large_to_be_read_is_refused():
    with pytest.raises(PhotographRefused, match="too large"):
        checked(_upload(jpeg_bytes(size=(8001, 8))))
    with (
        patch.object(photographs, "MAX_BYTES", 100),
        pytest.raises(PhotographRefused, match="too large"),
    ):
        checked(_upload(jpeg_bytes()))


def test_a_small_file_claiming_to_be_vast_is_refused():
    """The size is read from the file before anything is decoded."""
    content = bytearray(jpeg_bytes())
    frame = content.index(b"\xff\xc0")
    content[frame + 5 : frame + 9] = b"\xff\xff\xff\xff"
    with pytest.raises(PhotographRefused, match="too large"):
        checked(_upload(bytes(content)))


@pytest.mark.django_db
class TestUploading:
    @pytest.fixture(autouse=True)
    def signed_in(self, client, settings, tmp_path):
        settings.MEDIA_ROOT = str(tmp_path)
        client.force_login(User.objects.create_user("alice"))

    def test_a_refused_file_is_not_stored_and_the_reason_is_text(
        self, client, tmp_path
    ):
        response = client.post(
            "/ingest/upload-title/", {"image": _upload(b"<html></html>")}
        )
        assert response.status_code == 422
        assert response["Content-Type"].startswith("text/plain")
        assert "not a JPEG" in response.content.decode()
        assert not ScanResult.objects.exists()
        assert not list(tmp_path.rglob("*.*"))

    def test_the_stored_type_is_not_the_uploaders(self, client):
        """S3 serves a file as the type it was stored with."""
        with patch(
            "django.core.files.storage.FileSystemStorage.save",
            return_value="staging/x.jpg",
        ) as save:
            client.post(
                "/ingest/upload-title/",
                {"image": _upload(jpeg_bytes(), "x.html", "text/html")},
            )
        name, content = save.call_args.args[:2]
        assert name.endswith(".jpg")
        assert getattr(content, "content_type", None) is None
