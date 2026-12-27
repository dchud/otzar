"""Contract tests for the Claude SDK surface the OCR path depends on.

Every other test of ``extract_metadata_from_image`` replaces the
Anthropic client with a ``MagicMock``, which accepts any argument and
returns whatever it is told to. That is the right shape for testing this
project's own logic, and it is blind by construction to the thing most
likely to break it: the SDK changing under us. A renamed parameter or a
moved response attribute passes every one of those tests and fails only
against the real API, in the hands of someone photographing a book.

These tests run the real function against a mocked HTTP transport, so
genuine SDK code builds the request and parses the response. No network
call is made. What they verify is the SDK's contract, not the server's --
a change on Anthropic's side that the SDK still accepts would not be
caught here, and nothing short of a live call would catch it.
"""

import json

import anthropic
import httpx2
import pytest

from ingest.ocr import (
    OCR_FIELDS,
    OCR_RESPONSE_SCHEMA,
    OCRUnavailable,
    extract_metadata_from_image,
)

SAMPLE = {field: None for field in OCR_FIELDS} | {
    "title": "משנה תורה",
    "title_romanized": "Mishneh Torah",
}


def _reply(body, status=200):
    """Build a transport returning one canned Messages API response."""
    seen = {"calls": 0}

    def handler(request):
        seen["calls"] += 1
        seen["body"] = json.loads(request.content)
        return httpx2.Response(status, json=body)

    return httpx2.MockTransport(handler), seen


def _message(content, stop_reason="end_turn", **extra):
    return {
        "id": "msg_contract",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-6",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
        **extra,
    }


@pytest.fixture
def vision(monkeypatch):
    """Patch Anthropic construction to use a caller-supplied transport."""

    def build(transport):
        real = anthropic.Anthropic

        def factory(*args, **kwargs):
            kwargs["http_client"] = httpx2.Client(transport=transport)
            return real(*args, **kwargs)

        monkeypatch.setattr(anthropic, "Anthropic", factory)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    return build


def test_schema_reaches_the_wire_under_output_config(vision):
    """The parameter name and nesting the SDK accepts, not a mock's."""
    transport, seen = _reply(
        _message([{"type": "text", "text": json.dumps(SAMPLE)}])
    )
    vision(transport)

    metadata, usage = extract_metadata_from_image(b"jpeg bytes")

    assert metadata == SAMPLE
    assert usage == {
        "model": "claude-sonnet-5-6",
        "input_tokens": 1,
        "output_tokens": 1,
    }
    body = seen["body"]
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["format"]["schema"] == OCR_RESPONSE_SCHEMA
    # The deprecated spelling must not reappear alongside it.
    assert "output_format" not in body


def test_model_and_effort_reach_the_wire(vision, monkeypatch, settings):
    """The default model, and the effort beside the format, where the
    SDK puts them in the request body."""
    monkeypatch.delenv("CLAUDE_MODEL", raising=False)
    settings.OCR_EFFORT = "medium"
    transport, seen = _reply(
        _message([{"type": "text", "text": json.dumps(SAMPLE)}])
    )
    vision(transport)

    extract_metadata_from_image(b"jpeg bytes")

    body = seen["body"]
    assert body["model"] == "claude-sonnet-5-6"
    assert body["output_config"]["effort"] == "medium"
    assert "thinking" not in body


def test_reads_past_a_thinking_block(vision):
    """Thinking models put a reasoning block ahead of the answer."""
    transport, _ = _reply(
        _message(
            [
                {"type": "thinking", "thinking": "reading", "signature": "s"},
                {"type": "text", "text": json.dumps(SAMPLE)},
            ]
        )
    )
    vision(transport)

    metadata, _usage = extract_metadata_from_image(b"jpeg bytes")
    assert metadata == SAMPLE


def test_truncated_reply_is_not_treated_as_a_reading(vision):
    transport, _ = _reply(
        _message(
            [{"type": "text", "text": '{"title": "trunc'}],
            stop_reason="max_tokens",
        )
    )
    vision(transport)

    metadata, usage = extract_metadata_from_image(b"jpeg bytes")
    assert metadata is None
    # The reply was billed even though it was cut short.
    assert usage is not None


def test_the_answer_is_the_last_text_block(vision):
    transport, _ = _reply(
        _message(
            [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "text", "text": "Reading the page."},
                {"type": "text", "text": json.dumps(SAMPLE)},
            ]
        )
    )
    vision(transport)

    metadata, _usage = extract_metadata_from_image(b"jpeg bytes")
    assert metadata == SAMPLE


def test_a_reply_that_broke_the_schema_is_not_a_reading(vision):
    """The stop reason parses whether or not the SDK's types name it,
    and reaches the check."""
    transport, _ = _reply(
        _message(
            [{"type": "text", "text": json.dumps(SAMPLE)}],
            stop_reason="schema_enforcement_failed",
        )
    )
    vision(transport)

    metadata, usage = extract_metadata_from_image(b"jpeg bytes")
    assert metadata is None
    assert usage is not None


def test_refusal_is_not_treated_as_a_reading(vision):
    transport, _ = _reply(
        _message(
            [],
            stop_reason="refusal",
            stop_details={"type": "refusal", "reason": "declined"},
        )
    )
    vision(transport)

    metadata, usage = extract_metadata_from_image(b"jpeg bytes")
    assert metadata is None
    assert usage is not None


@pytest.mark.parametrize(
    "status,kind,says",
    [
        (401, "authentication_error", "access to the reading service"),
        (402, "billing_error", "access to the reading service"),
        (403, "permission_error", "access to the reading service"),
        (404, "not_found_error", "access to the reading service"),
        (400, "invalid_request_error", "Try another photograph"),
        (429, "rate_limit_error", "did not answer"),
        (500, "api_error", "did not answer"),
        (529, "overloaded_error", "did not answer"),
    ],
)
def test_each_error_says_what_to_do(vision, status, kind, says):
    """The SDK's error types must keep carrying the HTTP status."""
    transport, seen = _reply(
        {"type": "error", "error": {"type": kind, "message": "no"}},
        status=status,
    )
    vision(transport)

    with pytest.raises(OCRUnavailable, match=says) as raised:
        extract_metadata_from_image(b"jpeg bytes")

    assert raised.value.may_be_charged is False
    assert seen["calls"] == 1, "a refused call is not tried again"


@pytest.mark.parametrize(
    "error,charged",
    [
        (httpx2.ConnectError, False),
        (httpx2.ConnectTimeout, False),
        (httpx2.PoolTimeout, False),
        (httpx2.WriteError, True),
        (httpx2.WriteTimeout, True),
        (httpx2.ReadError, True),
        (httpx2.ReadTimeout, True),
        (httpx2.RemoteProtocolError, True),
    ],
)
def test_a_call_that_may_have_been_sent_may_have_been_charged(
    vision, error, charged
):
    """Only a call that never had a connection to go out on is known
    to have cost nothing. Once the request may have been sent, it may
    have been answered and billed, however the connection ended."""
    calls = []

    def handler(request):
        calls.append(request)
        raise error("no answer", request=request)

    vision(httpx2.MockTransport(handler))

    with pytest.raises(OCRUnavailable, match="did not answer") as raised:
        extract_metadata_from_image(b"jpeg bytes")

    assert raised.value.may_be_charged is charged
    assert len(calls) == 1
