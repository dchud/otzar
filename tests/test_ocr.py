import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils.html import strip_tags

from ingest.models import (
    OCR_LEASE_TIMEOUT,
    APIUsageLog,
    ScanResult,
    staging_image_path,
)
from ingest.ocr import (
    OCR_FIELDS,
    OCR_PROMPT,
    OCR_RESPONSE_SCHEMA,
    OCR_TIMEOUT,
    OCRUnavailable,
    extract_metadata_from_image,
)
from tests.candidates import named, published_by
from tests.photographs import photograph
from tests.scans import scan_with

BASE_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def user(db):
    return User.objects.create_user(
        username="cataloger", password="testpass123"
    )


@pytest.fixture
def client_logged_in(user):
    c = Client()
    c.force_login(User.objects.get(username="cataloger"))
    return c


SAMPLE_OCR_RESPONSE = {
    "title": "\u05de\u05e9\u05e0\u05d4 \u05ea\u05d5\u05e8\u05d4",
    "subtitle": None,
    "author": "\u05e8\u05de\u05d1\u05dd",
    "publisher": None,
    "place": "\u05d5\u05d9\u05dc\u05e0\u05d0",
    "date": "1862",
    "title_romanized": "Mishneh Torah",
    "author_romanized": "Maimonides",
}

# The usage half of what a real call to extract_metadata_from_image
# returns alongside its metadata. Tests that patch
# ingest.views.extract_metadata_from_image wholesale stand this in for
# the real function's second return value.
SAMPLE_USAGE = {
    "model": "claude-sonnet-5-6",
    "input_tokens": 1200,
    "output_tokens": 150,
}


def _mock_vision_client(
    mock_anthropic_cls,
    text,
    stop_reason="end_turn",
    blocks=None,
    model="claude-sonnet-5-6",
    input_tokens=1200,
    output_tokens=150,
):
    """Wire a mocked Anthropic client to return one vision response."""
    mock_client = MagicMock()
    mock_anthropic_cls.return_value = mock_client
    mock_message = MagicMock()
    mock_message.stop_reason = stop_reason
    mock_message.model = model
    mock_message.usage = MagicMock(
        input_tokens=input_tokens, output_tokens=output_tokens
    )
    mock_message.content = (
        blocks if blocks is not None else [MagicMock(type="text", text=text)]
    )
    mock_client.messages.create.return_value = mock_message
    return mock_client


class TestResponseSchema:
    """The request constrains the response format.

    The alternative \u2014 asking for JSON in the prompt and repairing what
    comes back \u2014 cannot tell a page the model could not read from a
    string the model could not serialize.
    """

    def test_schema_covers_every_key(self):
        assert set(OCR_RESPONSE_SCHEMA["properties"]) == set(OCR_FIELDS)
        assert set(OCR_RESPONSE_SCHEMA["required"]) == set(OCR_FIELDS)
        assert OCR_RESPONSE_SCHEMA["additionalProperties"] is False

    def test_every_field_accepts_null(self):
        """An unreadable field is null, not an omitted key."""
        for field, spec in OCR_RESPONSE_SCHEMA["properties"].items():
            variants = {option["type"] for option in spec["anyOf"]}
            assert variants == {"string", "null"}, field

    def test_prompt_leaves_serialization_to_the_schema(self):
        """Reading instructions belong in the prompt; framing does not."""
        assert "JSON" not in OCR_PROMPT

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_request_pins_the_response_format(
        self, mock_anthropic_cls, settings
    ):
        settings.OCR_EFFORT = "medium"
        mock_client = _mock_vision_client(
            mock_anthropic_cls, json.dumps(SAMPLE_OCR_RESPONSE)
        )

        extract_metadata_from_image(b"fake image bytes")

        kwargs = mock_client.messages.create.call_args.kwargs
        assert kwargs["output_config"] == {
            "format": {"type": "json_schema", "schema": OCR_RESPONSE_SCHEMA},
            "effort": "medium",
        }


class TestModelAndEffort:
    """What reads a title page: the model in ``CLAUDE_MODEL``, by default
    Sonnet 5.6, at the effort in ``OCR_EFFORT``, by default medium."""

    @patch("ingest.ocr.anthropic.Anthropic")
    def test_sonnet_5_6_reads_when_no_model_is_named(
        self, mock_anthropic_cls, monkeypatch
    ):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        monkeypatch.delenv("CLAUDE_MODEL", raising=False)
        mock_client = _mock_vision_client(
            mock_anthropic_cls, json.dumps(SAMPLE_OCR_RESPONSE)
        )

        extract_metadata_from_image(b"fake image bytes")

        kwargs = mock_client.messages.create.call_args.kwargs
        assert kwargs["model"] == "claude-sonnet-5-6"

    @pytest.mark.parametrize("effort", ["low", "high", "max"])
    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_the_effort_named_is_sent(
        self, mock_anthropic_cls, effort, settings
    ):
        settings.OCR_EFFORT = effort
        mock_client = _mock_vision_client(
            mock_anthropic_cls, json.dumps(SAMPLE_OCR_RESPONSE)
        )

        extract_metadata_from_image(b"fake image bytes")

        kwargs = mock_client.messages.create.call_args.kwargs
        assert kwargs["output_config"]["effort"] == effort

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_none_sends_no_effort(self, mock_anthropic_cls, settings):
        """For a model that takes no effort setting."""
        settings.OCR_EFFORT = "none"
        mock_client = _mock_vision_client(
            mock_anthropic_cls, json.dumps(SAMPLE_OCR_RESPONSE)
        )

        extract_metadata_from_image(b"fake image bytes")

        kwargs = mock_client.messages.create.call_args.kwargs
        assert kwargs["output_config"] == {
            "format": {"type": "json_schema", "schema": OCR_RESPONSE_SCHEMA}
        }

    @pytest.mark.parametrize(
        ("value", "effort"),
        [(None, "medium"), ("", "medium"), (" High ", "high")],
    )
    def test_the_effort_is_read_from_the_environment(self, value, effort):
        result = _read_effort(value)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == effort

    def test_an_unknown_effort_refuses_to_start(self):
        result = _read_effort("hard")
        assert result.returncode != 0
        assert "OCR_EFFORT is 'hard'" in result.stderr


_READ_EFFORT = """
import json
import dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
import django
from django.conf import settings
django.setup()
print(json.dumps(settings.OCR_EFFORT))
"""


def _read_effort(value):
    """Start Django with *value* as ``OCR_EFFORT``, or with none set,
    and print the setting it is read as."""
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "otzar.settings"}
    env.pop("OCR_EFFORT", None)
    if value is not None:
        env["OCR_EFFORT"] = value
    return subprocess.run(
        [sys.executable, "-c", _READ_EFFORT],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


class TestExtractMetadataFromImage:
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""})
    def test_no_api_key_is_said_to_be_the_reason(self):
        with pytest.raises(OCRUnavailable, match="access to the reading"):
            extract_metadata_from_image(b"fake image bytes")

    def test_a_call_is_over_before_its_lease_is(self):
        """Another device may read the same photograph once the lease
        runs out, so the wait for an answer has to end first."""
        waits = (OCR_TIMEOUT.connect, OCR_TIMEOUT.write, OCR_TIMEOUT.read)
        assert sum(waits) < OCR_LEASE_TIMEOUT.total_seconds()

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict(
        "os.environ",
        {"ANTHROPIC_API_KEY": "test-key", "CLAUDE_MODEL": "test-model"},
    )
    def test_reads_past_a_leading_thinking_block(self, mock_anthropic_cls):
        """Thinking models put a reasoning block ahead of the answer."""
        _mock_vision_client(
            mock_anthropic_cls,
            None,
            blocks=[
                MagicMock(type="thinking", thinking="Reading the page..."),
                MagicMock(type="text", text=json.dumps(SAMPLE_OCR_RESPONSE)),
            ],
        )

        metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata == SAMPLE_OCR_RESPONSE
        assert usage == SAMPLE_USAGE

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict(
        "os.environ",
        {"ANTHROPIC_API_KEY": "test-key", "CLAUDE_MODEL": "test-model"},
    )
    def test_successful_extraction(self, mock_anthropic_cls):
        mock_client = _mock_vision_client(
            mock_anthropic_cls, json.dumps(SAMPLE_OCR_RESPONSE)
        )

        metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata is not None
        assert (
            metadata["title"]
            == "\u05de\u05e9\u05e0\u05d4 \u05ea\u05d5\u05e8\u05d4"
        )
        assert metadata["date"] == "1862"
        assert metadata["title_romanized"] == "Mishneh Torah"
        assert usage == SAMPLE_USAGE

        # Verify API was called with the right model
        call_kwargs = mock_client.messages.create.call_args
        assert call_kwargs.kwargs["model"] == "test-model"

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_usage_reports_what_the_api_actually_ran(self, mock_anthropic_cls):
        """The logged model is the one the SDK echoes back, not the
        alias requested -- ``CLAUDE_MODEL`` can name a rolling alias, and
        cost monitoring needs the dated snapshot that was actually
        billed."""
        _mock_vision_client(
            mock_anthropic_cls,
            json.dumps(SAMPLE_OCR_RESPONSE),
            model="claude-sonnet-5-20260101",
            input_tokens=3456,
            output_tokens=234,
        )

        _metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert usage == {
            "model": "claude-sonnet-5-20260101",
            "input_tokens": 3456,
            "output_tokens": 234,
        }

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_gershayim_in_a_value_is_returned_intact(self, mock_anthropic_cls):
        """Hebrew title pages carry gershayim constantly."""
        payload = {
            **SAMPLE_OCR_RESPONSE,
            "author": "\u05e8\u05e9\u05f4\u05d9",
        }
        _mock_vision_client(mock_anthropic_cls, json.dumps(payload))

        metadata, _usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata["author"] == "\u05e8\u05e9\u05f4\u05d9"

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_a_quote_inside_a_hebrew_value_is_returned_intact(
        self, mock_anthropic_cls
    ):
        """A quotation mark between Hebrew letters is a quotation mark.

        Rewriting every such quote to a gershayim guessed at what the
        page said. An escaped quote in a schema-constrained response
        needs no guess.
        """
        quoted = '\u05e1\u05e4\u05e8 "\u05d4\u05d6\u05d5\u05d4\u05e8"'
        payload = {**SAMPLE_OCR_RESPONSE, "title": quoted}
        _mock_vision_client(mock_anthropic_cls, json.dumps(payload))

        metadata, _usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata["title"] == quoted
        assert "\u05f4" not in metadata["title"]

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_all_null_reading_is_an_answer_not_a_failure(
        self, mock_anthropic_cls
    ):
        """The model read the page and found nothing it could name.

        That is an extraction result, and it is not the same event as a
        call that never produced one.
        """
        empty = {field: None for field in OCR_FIELDS}
        _mock_vision_client(mock_anthropic_cls, json.dumps(empty))

        metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata == empty
        # The call still cost tokens even though nothing came of it.
        assert usage == SAMPLE_USAGE

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_an_error_without_a_status_is_no_answer(self, mock_anthropic_cls):
        import anthropic

        mock_client = MagicMock()
        mock_anthropic_cls.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.APIError(
            message="rate limit",
            request=MagicMock(),
            body=None,
        )

        with pytest.raises(OCRUnavailable, match="did not answer") as raised:
            extract_metadata_from_image(b"fake image bytes")
        assert raised.value.may_be_charged is False

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_truncated_response_returns_none(self, mock_anthropic_cls, caplog):
        """Constrained output is valid JSON unless the answer is cut off."""
        _mock_vision_client(
            mock_anthropic_cls,
            '{"title": "\u05de\u05e9\u05e0\u05d4',
            stop_reason="max_tokens",
        )

        metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata is None
        assert "truncated" in caplog.text
        # A truncated reply is still a billed call.
        assert usage == SAMPLE_USAGE

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_refused_response_returns_none(self, mock_anthropic_cls, caplog):
        """A refusal is exempt from the schema, so it is not an answer."""
        _mock_vision_client(
            mock_anthropic_cls,
            "I can't help with that.",
            stop_reason="refusal",
        )

        metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata is None
        assert "refused" in caplog.text
        assert usage == SAMPLE_USAGE

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_a_reply_that_broke_the_schema_returns_none(
        self, mock_anthropic_cls, caplog
    ):
        """The model says when its answer could not hold to the schema;
        whatever text it wrote is not a reading."""
        _mock_vision_client(
            mock_anthropic_cls,
            json.dumps(SAMPLE_OCR_RESPONSE),
            stop_reason="schema_enforcement_failed",
        )

        metadata, usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata is None
        assert "stop_reason=schema_enforcement_failed" in caplog.text
        assert usage == SAMPLE_USAGE

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_the_answer_is_the_last_text_block(self, mock_anthropic_cls):
        """Text the model writes on the way comes before its answer."""
        _mock_vision_client(
            mock_anthropic_cls,
            None,
            blocks=[
                MagicMock(type="thinking", thinking="Reading the page..."),
                MagicMock(type="text", text="The title is in large type."),
                MagicMock(type="text", text=json.dumps(SAMPLE_OCR_RESPONSE)),
            ],
        )

        metadata, _usage = extract_metadata_from_image(b"fake image bytes")

        assert metadata == SAMPLE_OCR_RESPONSE

    @patch("ingest.ocr.anthropic.Anthropic")
    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_response_without_a_text_block_returns_none(
        self, mock_anthropic_cls
    ):
        _mock_vision_client(
            mock_anthropic_cls,
            None,
            blocks=[MagicMock(type="thinking", thinking="...")],
        )

        metadata, usage = extract_metadata_from_image(b"fake image bytes")
        assert metadata is None
        assert usage == SAMPLE_USAGE


@pytest.mark.django_db
class TestTitlePageScanView:
    def test_requires_login(self, client):
        response = client.get("/ingest/scan-title/")
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_desktop_view(self, client_logged_in):
        response = client_logged_in.get("/ingest/scan-title/")
        assert response.status_code == 200
        assert b"Take or choose a photo" in response.content
        assert b'accept="image/*"' in response.content
        # A file input with capture opens the camera alone on a phone,
        # and one signed in with a password is to choose a photo too.
        assert b"capture=" not in response.content
        # Desktop view shows the QR handoff sidebar.
        assert b"Use your phone" in response.content
        assert b"target=title" in response.content
        # Polling pane is wired up.
        assert b'id="title-page-results"' in response.content
        assert b"No photos to review" in response.content

    def test_phone_view(self, user, client_logged_in):
        # Switch the session to phone-mode. phone_scan_auth always sets
        # both keys; the layout follows phone_scanner, and the target
        # only chooses the post-auth redirect.
        session = client_logged_in.session
        session["phone_scanner"] = True
        session["phone_scan_target"] = "title"
        session.save()

        response = client_logged_in.get("/ingest/scan-title/")
        assert response.status_code == 200
        assert b"<span>Take a photo</span>" in response.content
        assert b'capture="environment"' in response.content
        # No QR sidebar in phone mode.
        assert b"Use your phone" not in response.content
        # Capture form and poll pane are present.
        assert b'accept="image/*"' in response.content
        assert b'id="title-page-results"' in response.content


@pytest.mark.django_db
class TestTitlePageUploadView:
    def test_requires_login(self, client):
        response = client.post("/ingest/upload-title/")
        assert response.status_code == 302

    def test_rejects_get(self, client_logged_in):
        response = client_logged_in.get("/ingest/upload-title/")
        assert response.status_code == 405

    @patch("ingest.views.extract_metadata_from_image")
    def test_upload_defers_ocr(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        settings.MEDIA_ROOT = str(tmp_path)

        image = photograph("test.jpg")

        response = client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )

        assert response.status_code == 200
        # The photo's row is rendered, with the button that reads it.
        assert b"Read<span" in response.content
        # OCR is NOT invoked at upload time.
        mock_ocr.assert_not_called()

        from ingest.models import ScanResult

        scans = ScanResult.objects.filter(scan_type="ocr")
        assert scans.count() == 1
        scan = scans.first()
        assert scan.status == "awaiting_ocr"
        assert scan.ocr_output is None
        assert scan.image  # ImageField populated

    def test_retake_does_not_reuse_a_discarded_image_url(
        self, client_logged_in, tmp_path, settings
    ):
        """A retake gets its own URL, not the discarded photo's.

        Phone captures all arrive named image.jpg. Discarding deletes the
        stored file and frees that name, so a name derived from the upload
        puts the next photo on the URL the browser already has cached for
        the discarded one, and both devices keep showing the old image.
        """
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)

        def upload(color):
            image = photograph("image.jpg", color)
            client_logged_in.post(
                "/ingest/upload-title/", {"image": image}, format="multipart"
            )
            return ScanResult.objects.filter(scan_type="ocr").latest("id")

        first = upload("red")
        first_name = first.image.name

        client_logged_in.post(f"/ingest/scan-title/{first.pk}/discard/")
        first.refresh_from_db()
        assert not first.image

        second = upload("blue")
        assert second.image.name != first_name

    def test_two_uploads_of_one_filename_get_distinct_urls(
        self, client_logged_in, tmp_path, settings
    ):
        """Two live scans never share a URL either."""
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        for color in ("red", "blue"):
            image = photograph("image.jpg", color)
            client_logged_in.post(
                "/ingest/upload-title/", {"image": image}, format="multipart"
            )

        names = list(
            ScanResult.objects.filter(scan_type="ocr").values_list(
                "image", flat=True
            )
        )
        assert len(names) == 2
        assert len(set(names)) == 2

    def test_upload_no_image_keeps_no_scan(self, client_logged_in):
        response = client_logged_in.post("/ingest/upload-title/")
        assert response.status_code == 422
        assert b"No image uploaded" in response.content
        from ingest.models import ScanResult

        assert not ScanResult.objects.filter(scan_type="ocr").exists()

    def _upload_scan(self, client_logged_in, tmp_path, settings):
        """Helper: upload a fake image and return the resulting ScanResult."""
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("test.jpg")
        client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )
        return ScanResult.objects.filter(scan_type="ocr").first()

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_happy_path(
        self, mock_ocr, client_logged_in, user, tmp_path, settings
    ):
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 200
        assert b"Read from the photo" in response.content
        assert "משנה תורה".encode() in response.content
        assert b"Mishneh Torah" in response.content

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output == SAMPLE_OCR_RESPONSE
        mock_ocr.assert_called_once()

        log = APIUsageLog.objects.get()
        assert log.api == "ocr"
        assert log.model == SAMPLE_USAGE["model"]
        assert log.user == user
        assert log.input_tokens == SAMPLE_USAGE["input_tokens"]
        assert log.output_tokens == SAMPLE_USAGE["output_tokens"]
        assert log.produced_reading is True

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_can_be_re_run_on_pending(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """Re-running OCR on a scan whose status moved to pending (because
        an earlier run produced unusable metadata) re-extracts and replaces."""
        first = {**SAMPLE_OCR_RESPONSE, "title": "first attempt"}
        second = {**SAMPLE_OCR_RESPONSE, "title": "second attempt"}
        mock_ocr.side_effect = [
            (first, SAMPLE_USAGE),
            (second, SAMPLE_USAGE),
        ]

        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        scan.refresh_from_db()
        assert scan.ocr_output["title"] == "first attempt"

        # Same endpoint, scan now in 'pending' — re-runs cleanly.
        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert response.status_code == 200

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output["title"] == "second attempt"
        assert mock_ocr.call_count == 2

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_returns_409_when_image_discarded(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/discard/")

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert response.status_code == 409
        mock_ocr.assert_not_called()

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_handles_extraction_failure(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        mock_ocr.return_value = (None, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert response.status_code == 200
        assert b"Nothing could be read from this photo" in response.content

        scan.refresh_from_db()
        assert scan.status == "awaiting_ocr"
        assert scan.ocr_output is None

        # The call still cost tokens even though nothing came of it.
        log = APIUsageLog.objects.get()
        assert log.produced_reading is False

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_treats_an_all_null_reading_as_nothing_found(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """A reading with no fields in it is nothing to show the user.

        Extraction reports the empty reading and the failed call apart;
        the queue card treats both as work still to do.
        """
        mock_ocr.return_value = (
            {field: None for field in OCR_FIELDS},
            SAMPLE_USAGE,
        )
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 200
        assert b"Nothing could be read from this photo" in response.content

        scan.refresh_from_db()
        assert scan.status == "awaiting_ocr"
        assert scan.ocr_output is None

        # The model returned an answer, all-null field values -- that is
        # a reading (see extract_metadata_from_image's own docstring),
        # distinct from a call that never produced one.
        log = APIUsageLog.objects.get()
        assert log.produced_reading is True

    @patch("ingest.views.extract_metadata_from_image")
    def test_failure_response_carries_no_second_image(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """The failure notice is a message, not another copy of the card.

        The card already sits in the poll pane, so returning a card into
        the metadata pane put the same photo on screen twice, under a
        duplicated element id.
        """
        mock_ocr.return_value = (None, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert b"Nothing could be read from this photo" in response.content
        assert b"Read it again" in response.content
        assert b"<img" not in response.content
        assert (
            f'id="title-page-card-{scan.pk}"'.encode() not in response.content
        )

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_failure_after_success_keeps_previous_reading(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """If a re-run produces no metadata, the prior good reading is
        kept rather than discarded, with a notice about the failed
        attempt shown alongside it."""
        first = {**SAMPLE_OCR_RESPONSE, "title": "first attempt"}
        mock_ocr.side_effect = [(first, SAMPLE_USAGE), (None, SAMPLE_USAGE)]
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 200
        assert b"Read from the photo" in response.content
        assert b"first attempt" in response.content
        assert b"Reading it again found nothing" in response.content

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output["title"] == "first attempt"

        # Both calls cost tokens, including the one that produced
        # nothing usable, so both are logged and both count against the
        # daily cap.
        assert APIUsageLog.objects.count() == 2

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_response_includes_retry_and_discard_buttons(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert b"Read it again" in response.content
        assert b"Discard" in response.content

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_ocr_allows_any_cataloger(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """Every logged-in cataloger can act on any pending scan, not
        just the one who took the photo."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        User.objects.create_user(username="other", password="testpass123")
        c = Client()
        c.force_login(User.objects.get(username="other"))

        response = c.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert response.status_code == 200

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output == SAMPLE_OCR_RESPONSE

    def test_run_ocr_requires_post(self, client_logged_in, tmp_path, settings):
        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        response = client_logged_in.get(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert response.status_code == 405

    def test_discard_removes_image_and_marks_row(
        self, client_logged_in, tmp_path, settings
    ):
        import os

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        image_path = scan.image.path
        assert os.path.exists(image_path)

        response = client_logged_in.post(
            f"/ingest/scan-title/{scan.pk}/discard/"
        )
        assert response.status_code == 200
        assert response.content == b""

        scan.refresh_from_db()
        assert scan.status == "discarded"
        assert not scan.image
        assert not os.path.exists(image_path)

    def test_discard_leaves_the_photo_of_an_added_scan(
        self, client_logged_in, tmp_path, settings
    ):
        import os

        from ingest.models import ScanResult

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        ScanResult.objects.update(status="confirmed")
        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/discard/")

        scan.refresh_from_db()
        assert scan.status == "confirmed"
        assert os.path.exists(scan.image.path)

    def test_discard_is_idempotent(self, client_logged_in, tmp_path, settings):
        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/discard/")

        # Second call should still return 200, not raise.
        response = client_logged_in.post(
            f"/ingest/scan-title/{scan.pk}/discard/"
        )
        assert response.status_code == 200

    def test_discard_tolerates_missing_file(
        self, client_logged_in, tmp_path, settings
    ):
        import os

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        # Manually remove the file from disk while leaving the DB row alone.
        os.remove(scan.image.path)

        response = client_logged_in.post(
            f"/ingest/scan-title/{scan.pk}/discard/"
        )
        assert response.status_code == 200
        scan.refresh_from_db()
        assert scan.status == "discarded"

    def test_discard_allows_any_cataloger(
        self, client_logged_in, tmp_path, settings
    ):
        """Discarding is a queue action, not limited to the scan's
        owner."""
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        User.objects.create_user(username="other", password="testpass123")
        c = Client()
        c.force_login(User.objects.get(username="other"))

        response = c.post(f"/ingest/scan-title/{scan.pk}/discard/")
        assert response.status_code == 200

        scan.refresh_from_db()
        assert scan.status == "discarded"

    def test_discard_requires_post(self, client_logged_in, tmp_path, settings):
        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        response = client_logged_in.get(
            f"/ingest/scan-title/{scan.pk}/discard/"
        )
        assert response.status_code == 405


@pytest.mark.django_db
class TestTitlePagePoll:
    def _upload(self, c, tmp_path, settings):
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("p.jpg")
        c.post("/ingest/upload-title/", {"image": image}, format="multipart")
        return ScanResult.objects.filter(scan_type="ocr").first()

    def test_requires_login(self, client):
        response = client.get("/ingest/scan-title/poll/")
        assert response.status_code == 302

    def test_empty_state(self, client_logged_in):
        response = client_logged_in.get("/ingest/scan-title/poll/")
        assert response.status_code == 200
        assert b"No photos to review" in response.content

    def test_returns_owner_awaiting_scans(
        self, client_logged_in, user, tmp_path, settings
    ):
        scan = self._upload(client_logged_in, tmp_path, settings)
        response = client_logged_in.get("/ingest/scan-title/poll/")
        assert response.status_code == 200
        assert f"title-page-card-{scan.pk}".encode() in response.content

    def test_includes_other_users_scans(self, user, tmp_path, settings):
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        # Other user uploads a scan.
        other = User.objects.create_user(
            username="other", password="testpass123"
        )
        c_other = Client()
        c_other.force_login(User.objects.get(username="other"))
        image = photograph("x.jpg")
        c_other.post(
            "/ingest/upload-title/", {"image": image}, format="multipart"
        )
        other_scan = ScanResult.objects.filter(scanned_by=other).first()

        # Every cataloger sees every in-progress scan, not just their own.
        c = Client()
        c.force_login(User.objects.get(username="cataloger"))
        response = c.get("/ingest/scan-title/poll/")
        assert response.status_code == 200
        assert f"title-page-card-{other_scan.pk}".encode() in response.content

    def test_excludes_pending_without_ocr_output(
        self, client_logged_in, tmp_path, settings
    ):
        # A scan in 'pending' state with no ocr_output is a degenerate
        # state, but defend against it: only pending+ocr_output cards
        # should appear in the title-page poll.
        scan = self._upload(client_logged_in, tmp_path, settings)
        scan.status = "pending"
        scan.save(update_fields=["status"])

        response = client_logged_in.get("/ingest/scan-title/poll/")
        assert f"title-page-card-{scan.pk}".encode() not in response.content
        assert b"No photos to review" in response.content

    def test_includes_pending_with_ocr_output(
        self, client_logged_in, tmp_path, settings
    ):
        # Scans where OCR has succeeded but the user hasn't confirmed a
        # candidate yet must still appear so they can be resumed or
        # discarded. The row opens what was read, instead of reading the
        # photo again.
        scan = self._upload(client_logged_in, tmp_path, settings)
        scan.status = "pending"
        scan.ocr_output = {"title": "Some title"}
        scan.save(update_fields=["status", "ocr_output"])

        response = client_logged_in.get("/ingest/scan-title/poll/")
        assert f"title-page-card-{scan.pk}".encode() in response.content
        assert b"Open<span" in response.content
        assert b"Read<span" not in response.content

    def test_edit_metadata_endpoint_returns_form(
        self, client_logged_in, tmp_path, settings
    ):
        scan = self._upload(client_logged_in, tmp_path, settings)
        scan.status = "pending"
        scan.ocr_output = {
            "title": "Some title",
            "title_romanized": "Some Title",
        }
        scan.save(update_fields=["status", "ocr_output"])

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/edit/")
        assert response.status_code == 200
        assert b"Read from the photo" in response.content
        assert b"Some Title" in response.content
        # Form has the retry/discard buttons too.
        assert b"Read it again" in response.content
        assert b"Discard" in response.content

    def test_edit_metadata_409_when_no_ocr(
        self, client_logged_in, tmp_path, settings
    ):
        scan = self._upload(client_logged_in, tmp_path, settings)
        # awaiting_ocr (no ocr_output yet)
        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/edit/")
        assert response.status_code == 409

    def test_edit_metadata_allows_any_cataloger(
        self, client_logged_in, tmp_path, settings
    ):
        scan = self._upload(client_logged_in, tmp_path, settings)
        scan.status = "pending"
        scan.ocr_output = {"title": "x"}
        scan.save(update_fields=["status", "ocr_output"])

        User.objects.create_user(username="other", password="testpass123")
        c = Client()
        c.force_login(User.objects.get(username="other"))
        response = c.post(f"/ingest/scan-title/{scan.pk}/edit/")
        assert response.status_code == 200
        assert b"Read from the photo" in response.content

    def test_staff_sees_all_awaiting(self, user, tmp_path, settings):
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        # Non-staff user uploads.
        c_user = Client()
        c_user.force_login(User.objects.get(username="cataloger"))
        image = photograph("p.jpg")
        c_user.post(
            "/ingest/upload-title/", {"image": image}, format="multipart"
        )
        scan = ScanResult.objects.filter(scanned_by=user).first()

        # Staff user sees the user's scan in their poll.
        User.objects.create_user(
            username="admin", password="testpass123", is_staff=True
        )
        c_staff = Client()
        c_staff.force_login(User.objects.get(username="admin"))
        response = c_staff.get("/ingest/scan-title/poll/")
        assert f"title-page-card-{scan.pk}".encode() in response.content

    @patch("ingest.views.title_search")
    def test_search_cascade(self, search, client_logged_in):
        from sources.cascade import CascadeResult

        search.return_value = {
            "NLI": CascadeResult(
                query_used="test",
                step="title",
                records=[
                    {
                        "title": "Test Book",
                        "authors": [named("Some Author")],
                        "date": "1900",
                        "publishers": [
                            published_by("Some Press", "Jerusalem")
                        ],
                        "place": "Jerusalem",
                        "isbn": "123",
                        "source_catalog": "NLI",
                    }
                ],
                total_hits=1,
            ),
            "LC": CascadeResult(),
        }

        response = client_logged_in.post(
            "/ingest/upload-title/",
            {
                "action": "search",
                "scan_id": scan_with(scan_type="ocr").pk,
                "title": "\u05de\u05e9\u05e0\u05d4 \u05ea\u05d5\u05e8\u05d4",
                "title_romanized": "Mishneh Torah",
                "date": "1862",
                "author": "",
                "author_romanized": "",
                "subtitle": "",
                "publisher": "",
                "place": "",
            },
        )

        assert response.status_code == 200
        search.assert_called_once()
        # Candidates render fully \u2014 title, author, date, publisher, ISBN
        # all visible. Guards against the bug where the OCR cascade-search
        # path passed raw candidates instead of {"data": ..., "json": ...}
        # so every cell rendered empty.
        assert b"Test Book" in response.content
        assert b"Some Author" in response.content
        assert b"1900" in response.content
        assert b"Some Press" in response.content
        assert b"Jerusalem" in response.content
        assert "ISBN 123" in strip_tags(response.content.decode())
        assert b"National Library of Israel" in response.content

    @patch("ingest.views.title_search")
    def test_search_cascade_shows_matched_step(self, search, client_logged_in):
        """The results header names which cascade step matched for each
        catalog, so a broad title-only fallback doesn't read the same
        as a match on publisher, place, and date."""
        from sources.cascade import CascadeResult

        search.return_value = {
            "NLI": CascadeResult(
                query_used='alma.title="Test Book"',
                step="title",
                records=[
                    {
                        "title": "Test Book",
                        "source_catalog": "NLI",
                    }
                ],
                total_hits=1,
            ),
            "LC": CascadeResult(),
        }

        response = client_logged_in.post(
            "/ingest/upload-title/",
            {
                "action": "search",
                "scan_id": scan_with(scan_type="ocr").pk,
                "title": "משנה תורה",
                "title_romanized": "Mishneh Torah",
                "date": "",
                "author": "",
                "author_romanized": "",
                "subtitle": "",
                "publisher": "",
                "place": "",
            },
        )

        assert response.status_code == 200
        text = " ".join(strip_tags(response.content.decode()).split())
        assert "NLI: matched on title, with alma.title=" in text
        assert b"alma.title=&quot;Test Book&quot;" in response.content
        assert "LC: nothing matched" in text

    @patch("ingest.views.title_search")
    def test_search_cascade_reports_a_failed_source(
        self, search, client_logged_in
    ):
        """A catalog that could not be searched is called out rather
        than silently contributing nothing to the candidate list."""
        from sources.cascade import CascadeResult

        search.return_value = {
            "NLI": CascadeResult(error="timed out"),
            "LC": CascadeResult(),
        }

        response = client_logged_in.post(
            "/ingest/upload-title/",
            {
                "action": "search",
                "scan_id": scan_with(scan_type="ocr").pk,
                "title": "Test",
                "title_romanized": "",
                "date": "",
                "author": "",
                "author_romanized": "",
                "subtitle": "",
                "publisher": "",
                "place": "",
            },
        )

        assert response.status_code == 200
        assert b"Could not search the National Library of Israel." in (
            response.content
        )


class TestOCRLease:
    """A run of OCR is visible to every device, not just the clicking one.

    The spinner on the button is driven by htmx's .htmx-request class,
    which only ever lands in the browser that started the request. The
    other device polls, renders from the database, and saw a row still
    in awaiting_ocr — an idle, clickable Read button inviting a
    second call to the vision API on the same image.

    ``ocr_started_at`` is that missing shared state, held as a lease
    rather than a status so a process that dies mid-call cannot strand
    the row: the lease simply ages out.
    """

    def _upload_scan(self, client_logged_in, tmp_path, settings):
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("test.jpg")
        client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )
        return ScanResult.objects.filter(scan_type="ocr").first()

    @patch("ingest.views.extract_metadata_from_image")
    def test_lease_is_held_while_extraction_runs(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """The lease must be visible to a concurrent reader mid-call.

        Asserting after the response returns would prove nothing — the
        lease is cleared by then. The check has to happen while the
        vision call is in flight, which is what a polling second device
        is doing.
        """
        from ingest.models import ScanResult

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        seen = {}

        def observe(_image_bytes):
            fresh = ScanResult.objects.get(pk=scan.pk)
            seen["ocr_started_at"] = fresh.ocr_started_at
            return SAMPLE_OCR_RESPONSE, SAMPLE_USAGE

        mock_ocr.side_effect = observe
        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert seen["ocr_started_at"] is not None

    @patch("ingest.views.extract_metadata_from_image")
    def test_lease_released_on_success(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        scan.refresh_from_db()
        assert scan.ocr_started_at is None

    @patch("ingest.views.extract_metadata_from_image")
    def test_lease_released_when_extraction_returns_none(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        mock_ocr.return_value = (None, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        scan.refresh_from_db()
        assert scan.ocr_started_at is None

    @patch("ingest.views.extract_metadata_from_image")
    def test_lease_released_when_extraction_raises(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """An exception must not strand the row behind a held lease."""
        mock_ocr.side_effect = RuntimeError("vision API exploded")
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        with pytest.raises(RuntimeError):
            client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        scan.refresh_from_db()
        assert scan.ocr_started_at is None

    @patch("ingest.views.extract_metadata_from_image")
    def test_second_run_rejected_while_lease_is_live(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """The other device's click must not spend a second API call."""
        from django.utils import timezone

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        scan.ocr_started_at = timezone.now()
        scan.save(update_fields=["ocr_started_at"])

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 409
        mock_ocr.assert_not_called()

    @patch("ingest.views.extract_metadata_from_image")
    def test_run_proceeds_once_lease_has_aged_out(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """A crashed run leaves a lease behind; it must not be permanent."""
        from datetime import timedelta

        from django.utils import timezone

        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        scan.ocr_started_at = timezone.now() - timedelta(minutes=5)
        scan.save(update_fields=["ocr_started_at"])

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 200
        mock_ocr.assert_called_once()

    def test_poll_card_shows_reading_state_while_lease_live(
        self, client_logged_in, tmp_path, settings
    ):
        """This is the whole point: the second device sees the run."""
        from django.utils import timezone

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        scan.ocr_started_at = timezone.now()
        scan.save(update_fields=["ocr_started_at"])

        response = client_logged_in.get("/ingest/scan-title/poll/")

        assert f"title-page-card-{scan.pk}".encode() in response.content
        assert "Reading…".encode() in response.content
        assert b"disabled" in response.content

    def test_poll_card_offers_run_ocr_when_no_lease(
        self, client_logged_in, tmp_path, settings
    ):
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.get("/ingest/scan-title/poll/")

        assert f"title-page-card-{scan.pk}".encode() in response.content
        assert b"Read<span" in response.content


class TestSearchProgress:
    """The catalog search can take ten seconds.

    A catalog can be asked several questions, spaced by
    ``SRU_REQUEST_DELAY``, so the wait is long enough that a static
    "Searching…" beside the button reads as though nothing is
    happening. The button carries its own state, as Read already
    does, and the detail beside it names the catalogs being queried.
    """

    def _upload_scan(self, client_logged_in, tmp_path, settings):
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("test.jpg")
        client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )
        return ScanResult.objects.filter(scan_type="ocr").first()

    @patch("ingest.views.extract_metadata_from_image")
    def test_search_button_carries_its_own_busy_state(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        body = response.content.decode()

        assert "Search catalogs" in body
        # The busy label sits inside the button, not in a detached span.
        button = body[body.index("Search catalogs") - 900 :]
        assert "btn-idle" in button
        assert "btn-busy" in button
        assert "Searching…" in button

    @patch("ingest.views.extract_metadata_from_image")
    def test_search_detail_names_the_catalogs_queried(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """One request covers both catalogs, so the browser cannot know
        which is in flight. It can honestly say which will be asked."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        body = response.content.decode()

        assert "National Library of Israel" in body
        assert "Library of Congress" in body

    @patch("ingest.views.extract_metadata_from_image")
    def test_no_detached_search_spinner_remains(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """The old grey span beside the button is gone, not doubled up."""
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        body = response.content.decode()

        assert body.count("Searching…") == 1


class TestOCRLeaseRaces:
    """The lease has to hold under the races it exists to prevent."""

    def _upload_scan(self, client_logged_in, tmp_path, settings):
        from ingest.models import ScanResult

        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("test.jpg")
        client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )
        return ScanResult.objects.filter(scan_type="ocr").first()

    def test_lease_cannot_be_taken_twice(
        self, client_logged_in, tmp_path, settings
    ):
        """Checking then setting leaves a window; claiming must be one
        statement the database arbitrates."""
        from ingest.views import _take_ocr_lease

        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        assert _take_ocr_lease(scan) is True
        assert _take_ocr_lease(scan) is False

    def test_stale_lease_can_be_reclaimed(
        self, client_logged_in, tmp_path, settings
    ):
        from datetime import timedelta

        from django.utils import timezone

        from ingest.views import _take_ocr_lease

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        scan.ocr_started_at = timezone.now() - timedelta(minutes=5)
        scan.save(update_fields=["ocr_started_at"])

        assert _take_ocr_lease(scan) is True

    @patch("ingest.views.extract_metadata_from_image")
    def test_discard_during_run_is_not_undone(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """The row is read before a 5-9 second call and written after.

        A discard from the other device lands in between, and writing
        the result back resurrected the scan as a card with no image
        whose only button always 409s.
        """
        from ingest.models import ScanResult

        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        def discard_midway(_image_bytes):
            ScanResult.objects.filter(pk=scan.pk).update(
                status="discarded", image=""
            )
            return SAMPLE_OCR_RESPONSE, SAMPLE_USAGE

        mock_ocr.side_effect = discard_midway
        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        scan.refresh_from_db()
        assert scan.status == "discarded"
        assert not scan.ocr_output

        # The call still happened and still cost tokens before the
        # discard landed, so it is still logged.
        assert APIUsageLog.objects.count() == 1

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_photo_whose_book_was_added_is_not_read_again(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """Adding a book moves its photo to the record. Where the storage
        failed, the scan kept the photo, and reading it again put the
        added scan back in the queue."""
        from catalog.models import Record
        from ingest.models import ScanResult

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        record = Record.objects.create(title="Mishneh Torah")
        ScanResult.objects.filter(pk=scan.pk).update(
            status="confirmed",
            created_record=record,
            ocr_output=SAMPLE_OCR_RESPONSE,
        )

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 409
        assert b"has been added to the catalog" in response.content
        mock_ocr.assert_not_called()
        scan.refresh_from_db()
        assert scan.status == "confirmed"
        assert not ScanResult.objects.filter(status="pending").exists()

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_book_added_during_the_run_is_not_put_back(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """The other device adds the book while the photo is being read,
        and the photo could not be moved to the record."""
        from catalog.models import Record
        from ingest.models import ScanResult

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        record = Record.objects.create(title="Mishneh Torah")

        def added_midway(_image_bytes):
            ScanResult.objects.filter(pk=scan.pk).update(
                status="confirmed", created_record=record
            )
            return SAMPLE_OCR_RESPONSE, SAMPLE_USAGE

        mock_ocr.side_effect = added_midway
        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert b"was added to the catalog while" in response.content
        scan.refresh_from_db()
        assert scan.status == "confirmed"
        assert not scan.ocr_output

    @patch("ingest.views.extract_metadata_from_image")
    def test_busy_response_is_renderable(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """htmx does not swap 4xx bodies by default, so a bare string
        409 left the other device's click doing nothing at all."""
        from django.utils import timezone

        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        scan.ocr_started_at = timezone.now()
        scan.save(update_fields=["ocr_started_at"])

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 409
        assert b"already being read" in response.content
        assert b"<" in response.content, "409 body must be renderable HTML"
        mock_ocr.assert_not_called()

    def test_upload_and_poll_return_the_same_cards(
        self, client_logged_in, tmp_path, settings
    ):
        """The comment on title_page_upload claims these are
        interchangeable; they were not, so an already-OCR'd card
        vanished on upload and came back on the next poll."""
        from ingest.models import ScanResult

        done = self._upload_scan(client_logged_in, tmp_path, settings)
        done.status = "pending"
        done.ocr_output = SAMPLE_OCR_RESPONSE
        done.save(update_fields=["status", "ocr_output"])

        image = photograph("test.jpg")
        upload = client_logged_in.post(
            "/ingest/upload-title/", {"image": image}, format="multipart"
        )
        poll = client_logged_in.get("/ingest/scan-title/poll/")

        new = ScanResult.objects.filter(status="awaiting_ocr").first()
        for pk in (done.pk, new.pk):
            marker = f"title-page-card-{pk}".encode()
            assert marker in upload.content, f"upload dropped card {pk}"
            assert marker in poll.content, f"poll dropped card {pk}"


@pytest.mark.django_db
class TestAPIUsageLog:
    """The daily cap the OCR log feeds run_ocr's check with."""

    def test_the_cap_is_the_setting(self, settings):
        settings.OCR_DAILY_CALL_CAP = 7
        assert APIUsageLog.daily_cap() == 7

    def test_reserving_stops_at_the_cap(self, settings, user):
        settings.OCR_DAILY_CALL_CAP = 2
        assert APIUsageLog.reserve(user) is not None
        assert APIUsageLog.reserve(user) is not None
        assert APIUsageLog.reserve(user) is None
        assert APIUsageLog.calls_today() == 2

    def test_calls_today_counts_ocr_rows_only(self, user):
        APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        # A row logged under some other api namespace is not an OCR
        # call and does not count against the OCR cap.
        APIUsageLog.objects.create(
            api="other", user=user, input_tokens=1, output_tokens=1
        )
        assert APIUsageLog.calls_today() == 2

    def test_calls_today_excludes_calls_from_before_local_midnight(self, user):
        from datetime import timedelta

        from django.utils import timezone

        old = APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        APIUsageLog.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=1)
        )
        assert APIUsageLog.calls_today() == 0


@pytest.mark.django_db
class TestOCRDailyCap:
    """run_ocr checks the cap before it takes the lease or spends
    anything -- a cap enforced after the call would not be a cap."""

    def _upload_scan(self, client_logged_in, tmp_path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("test.jpg")
        client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )
        return ScanResult.objects.filter(scan_type="ocr").first()

    @patch("ingest.views.extract_metadata_from_image")
    def test_call_is_refused_once_the_cap_is_reached(
        self, mock_ocr, client_logged_in, user, tmp_path, settings
    ):
        settings.OCR_DAILY_CALL_CAP = 1
        APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 429
        assert b"limit of 1 title page readings" in response.content
        assert b"midnight" in response.content
        assert b"<" in response.content, "429 body must be renderable HTML"

        # No lease taken, no call made: refused before either happened.
        mock_ocr.assert_not_called()
        scan.refresh_from_db()
        assert scan.status == "awaiting_ocr"
        assert scan.ocr_started_at is None

    @patch("ingest.views.extract_metadata_from_image")
    def test_refusal_names_the_zone_whose_midnight_resets_the_cap(
        self, mock_ocr, client_logged_in, user, tmp_path, settings
    ):
        """A cataloger in another zone would otherwise read "midnight"
        as their own."""
        settings.TIME_ZONE = "America/New_York"
        settings.OCR_DAILY_CALL_CAP = 1
        APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 429
        assert (
            b"Try again after midnight, America/New_York time."
            in response.content
        )

    @patch("ingest.views.extract_metadata_from_image")
    def test_call_proceeds_just_under_the_cap(
        self, mock_ocr, client_logged_in, user, tmp_path, settings
    ):
        settings.OCR_DAILY_CALL_CAP = 2
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 200
        mock_ocr.assert_called_once()
        assert APIUsageLog.objects.count() == 2

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_call_is_counted_before_it_is_made(
        self, mock_ocr, client_logged_in, user, tmp_path, settings
    ):
        """Calls run for seconds, so one counted only afterwards would
        let every other request in that time past the cap."""
        scan = self._upload_scan(client_logged_in, tmp_path, settings)
        counted = []

        def read(_image_bytes):
            counted.append(APIUsageLog.calls_today())
            return SAMPLE_OCR_RESPONSE, SAMPLE_USAGE

        mock_ocr.side_effect = read
        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert counted == [1]
        assert APIUsageLog.calls_today() == 1

    @patch("ingest.views.extract_metadata_from_image")
    def test_cap_is_a_shared_budget_across_users(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """One Anthropic key, one bill: another user's calls count too."""
        settings.OCR_DAILY_CALL_CAP = 1
        other = User.objects.create_user(
            username="other-cataloger", password="testpass123"
        )
        APIUsageLog.objects.create(
            api="ocr", user=other, input_tokens=1, output_tokens=1
        )
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 429
        mock_ocr.assert_not_called()

    @patch("ingest.views.extract_metadata_from_image")
    def test_cap_resets_at_local_midnight(
        self, mock_ocr, client_logged_in, user, tmp_path, settings
    ):
        from datetime import timedelta

        from django.utils import timezone

        settings.OCR_DAILY_CALL_CAP = 1
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        yesterday = APIUsageLog.objects.create(
            api="ocr", user=user, input_tokens=1, output_tokens=1
        )
        APIUsageLog.objects.filter(pk=yesterday.pk).update(
            created_at=timezone.now() - timedelta(days=1)
        )
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        response = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        assert response.status_code == 200
        mock_ocr.assert_called_once()

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_retry_after_a_failed_reading_counts_against_the_cap(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        """Each call that reaches the model costs money, so each one
        counts -- a retry loop on a bad photo is exactly what the cap
        exists to bound."""
        settings.OCR_DAILY_CALL_CAP = 2
        mock_ocr.side_effect = [(None, SAMPLE_USAGE), (None, SAMPLE_USAGE)]
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        second = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert second.status_code == 200
        assert APIUsageLog.calls_today() == 2

        third = client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")
        assert third.status_code == 429


@pytest.mark.django_db
class TestAPIUsageLogWriteFailure:
    """A call that cannot be counted is not made, and one already made
    is not lost because its cost could not be written down."""

    def _upload_scan(self, client_logged_in, tmp_path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        image = photograph("test.jpg")
        client_logged_in.post(
            "/ingest/upload-title/",
            {"image": image},
            format="multipart",
        )
        return ScanResult.objects.filter(scan_type="ocr").first()

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_db_write_failure_does_not_lose_a_successful_reading(
        self, mock_ocr, client_logged_in, tmp_path, settings, caplog
    ):
        mock_ocr.return_value = (SAMPLE_OCR_RESPONSE, SAMPLE_USAGE)
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        with patch(
            "ingest.views.APIUsageLog.record_usage",
            side_effect=Exception("database is down"),
        ):
            response = client_logged_in.post(
                f"/ingest/scan-title/{scan.pk}/ocr/"
            )

        assert response.status_code == 200
        assert b"Read from the photo" in response.content

        scan.refresh_from_db()
        assert scan.status == "pending"
        assert scan.ocr_output == SAMPLE_OCR_RESPONSE

        assert APIUsageLog.calls_today() == 1
        assert "Failed to record the usage" in caplog.text

    @patch("ingest.views.extract_metadata_from_image")
    def test_a_call_that_cannot_be_counted_is_not_made(
        self, mock_ocr, client_logged_in, tmp_path, settings
    ):
        scan = self._upload_scan(client_logged_in, tmp_path, settings)

        with (
            patch(
                "ingest.views.APIUsageLog.objects.create",
                side_effect=RuntimeError("database is down"),
            ),
            pytest.raises(RuntimeError),
        ):
            client_logged_in.post(f"/ingest/scan-title/{scan.pk}/ocr/")

        mock_ocr.assert_not_called()
        scan.refresh_from_db()
        assert scan.ocr_started_at is None


@pytest.mark.django_db
class TestReadingUnavailable:
    """Why there is no reading is said, when the photograph is not why."""

    @pytest.fixture
    def scan(self, client_logged_in, tmp_path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        client_logged_in.post("/ingest/upload-title/", {"image": photograph()})
        return ScanResult.objects.get()

    def _read(self, client, scan, error):
        with patch(
            "ingest.views.extract_metadata_from_image", side_effect=error
        ):
            return client.post(f"/ingest/scan-title/{scan.pk}/ocr/")

    def test_the_reason_takes_the_place_of_the_advice(
        self, client_logged_in, scan
    ):
        response = self._read(
            client_logged_in, scan, OCRUnavailable("It is switched off.")
        )

        html = response.content.decode()
        assert "It is switched off." in html
        assert "sharper" not in html
        scan.refresh_from_db()
        assert scan.status == "awaiting_ocr"
        assert scan.ocr_started_at is None

    def test_an_earlier_reading_is_kept(self, client_logged_in, scan):
        scan.status = "pending"
        scan.ocr_output = SAMPLE_OCR_RESPONSE
        scan.save()

        response = self._read(
            client_logged_in, scan, OCRUnavailable("It is switched off.")
        )

        html = response.content.decode()
        assert "It is switched off." in html
        assert "Mishneh Torah" in html
        scan.refresh_from_db()
        assert scan.ocr_output == SAMPLE_OCR_RESPONSE

    def test_a_call_that_spent_nothing_is_not_counted(
        self, client_logged_in, scan
    ):
        self._read(client_logged_in, scan, OCRUnavailable("No."))
        assert APIUsageLog.calls_today() == 0

    def test_a_call_that_may_have_been_charged_is_counted(
        self, client_logged_in, scan
    ):
        self._read(
            client_logged_in, scan, OCRUnavailable("No.", may_be_charged=True)
        )
        call = APIUsageLog.objects.get()
        assert call.api == "ocr"
        assert call.model == ""
        assert call.produced_reading is False


class TestStagingImagePath:
    """The stored name has to describe the bytes that are stored.

    Everything reaching this field is JPEG: the capture form re-encodes
    what it can decode, and submits the original only when it is already
    JPEG.
    """

    def test_png_name_is_renamed(self):
        path = staging_image_path(None, "screenshot.png")
        assert path.endswith(".jpg")

    def test_heic_name_is_renamed(self):
        path = staging_image_path(None, "IMG_0042.HEIC")
        assert path.endswith(".jpg")

    def test_extensionless_name_is_named(self):
        path = staging_image_path(None, "image")
        assert path.endswith(".jpg")

    def test_jpeg_names_are_kept(self):
        assert staging_image_path(None, "photo.jpg").endswith(".jpg")
        assert staging_image_path(None, "photo.JPEG").endswith(".jpeg")

    def test_each_upload_gets_its_own_name(self):
        first = staging_image_path(None, "image.jpg")
        second = staging_image_path(None, "image.jpg")
        assert first != second
        assert first.startswith("staging/")


_READ_CAP = """
import django
from django.conf import settings
django.setup()
print(settings.OCR_DAILY_CALL_CAP)
"""


def read_cap(value):
    """Read OCR_DAILY_CALL_CAP in a fresh interpreter, where settings.py
    parses it at import. An empty value stands for an unset one:
    python-dotenv does not replace a variable already set, so the
    developer's .env cannot supply one.
    """
    return subprocess.run(
        [sys.executable, "-c", _READ_CAP],
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "otzar.settings",
            "OCR_DAILY_CALL_CAP": value,
        },
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize(("value", "cap"), [("", "500"), (" 7 ", "7")])
def test_the_cap_is_read_from_the_environment(value, cap):
    result = read_cap(value)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == cap


@pytest.mark.parametrize("value", ["fifty", "0", "-1", "2.5"])
def test_a_cap_that_is_not_a_whole_number_stops_the_app(value):
    result = read_cap(value)

    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert f"OCR_DAILY_CALL_CAP is {value!r}" in result.stderr
