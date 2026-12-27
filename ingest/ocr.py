"""OCR module: extract bibliographic metadata from title page images using the Anthropic Messages API with image input."""

import base64
import json
import logging
import os

import anthropic
import httpx2
from django.conf import settings

logger = logging.getLogger(__name__)

# The keys a title-page reading produces. The schema below turns
# them into the response format the model is constrained to, so the
# reply arrives as valid JSON with every key present and no repair
# step between the model and the caller. Hebrew title pages are full of
# gershayim (רש״י, תשע״ד), and a quotation mark in a value is only a
# problem when the model has to serialize the reply unaided.
OCR_FIELDS = (
    "title",
    "subtitle",
    "publisher",
    "place",
    "date",
    "title_romanized",
    "author",
    "author_romanized",
    "edition",
)

OCR_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        field: {"anyOf": [{"type": "string"}, {"type": "null"}]}
        for field in OCR_FIELDS
    },
    "required": list(OCR_FIELDS),
    "additionalProperties": False,
}

# How long to wait for an answer: less, in all, than the two minutes
# after which another device may read the same photograph
# (``ingest.models.OCR_LEASE_TIMEOUT``).
OCR_TIMEOUT = anthropic.Timeout(80, connect=10, write=20)

NOT_SET_UP = (
    "Title pages cannot be read: this site's access to the reading service "
    "is missing or was refused. An administrator can find the reason in the "
    "app's log. Until then, scan the barcode or enter the book by hand."
)
REFUSED = (
    "The reading service refused this request. Try another photograph; if "
    "that is refused too, tell an administrator."
)
NO_ANSWER = (
    "The reading service did not answer. Try again in a few minutes. If it "
    "keeps happening, tell an administrator."
)


class OCRUnavailable(Exception):
    """No reading was made, for a reason other than the photograph.

    The message is for the person who asked. ``may_be_charged`` is true
    when the call may have been answered and billed all the same.
    """

    def __init__(self, message, *, may_be_charged=False):
        super().__init__(message)
        self.may_be_charged = may_be_charged


# The errors of the SDK's HTTP client that show a request never left:
# no connection was made, or none was free to send it on.
NEVER_SENT = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout)


def _unavailable(error):
    """Say what an error from the Anthropic SDK means to the person."""
    if isinstance(error, anthropic.APIConnectionError):
        # A timeout is one of these. A request that may have been sent
        # may have been answered and billed, however the connection
        # ended after it.
        sent = not isinstance(error.__cause__, NEVER_SENT)
        return OCRUnavailable(NO_ANSWER, may_be_charged=sent)
    status = getattr(error, "status_code", None)
    # 401, 402 and 403: the key or its account. 404: the model's name.
    if status in (401, 402, 403, 404):
        return OCRUnavailable(NOT_SET_UP)
    # 400 is a spending limit reached as well as an image that cannot be
    # processed, and nothing but the wording tells them apart.
    if status in (400, 413, 422):
        return OCRUnavailable(REFUSED)
    return OCRUnavailable(NO_ANSWER)


OCR_PROMPT = (
    "This is a photograph of a Hebrew book title page. "
    "Read ALL the Hebrew text on the page and extract:\n"
    "1. title - the main title (largest text)\n"
    "2. subtitle - secondary title text, if any\n"
    "3. publisher - publisher/printer name\n"
    "4. place - city of publication\n"
    "5. date - year of publication, as printed. Copy a Hebrew year letter "
    "by letter and do not convert it. Where some letters of a verse are "
    "marked to give the year, give those letters alone, from the highest in "
    "value to the lowest, with gershayim before the last. Add the Gregorian "
    "year only where the page prints it too.\n"
    "6. title_romanized - the main title transliterated to Latin script "
    "using ALA-LC Hebrew romanization rules:\n"
    '   - \u05e9\u05c1 = "sh", \u05e9\u05c2 = "s"\n'
    '   - \u05d7 = "\u1e25", \u05db (spirant) = "kh", \u05e2 = "\u02bb"\n'
    "   - No distinction for dagesh except \u05e4/\u05e4\u05bc \u2192 f/p\n"
    '   - Article \u05d4 prefix \u2192 "ha-" (hyphenated)\n'
    '   - Vowels per standard: \u05e7\u05de\u05e5 = "a", \u05e6\u05d9\u05e8\u05d4 = "e", \u05d7\u05d5\u05dc\u05dd = "o"\n'
    "7. author - the name, as printed on the title page, of whoever wrote "
    "the work that the title names. For a commentary that is the "
    "commentator, and not the author of the work it is printed with "
    "(often introduced by words like \u05de\u05d0\u05ea, \u05de\u05d4\u05e8\u05d1, \u05d7\u05d9\u05d1\u05e8\u05d5, etc.)\n"
    "8. author_romanized - the author's name transliterated to Latin script "
    "using ALA-LC Hebrew romanization rules\n"
    "9. edition - what the page says of this edition or printing, if "
    "anything (often introduced by words like \u05de\u05d4\u05d3\u05d5\u05e8\u05d4 or \u05d4\u05d5\u05e6\u05d0\u05d4 \u05d7\u05d3\u05e9\u05d4)\n\n"
    "IMPORTANT RULES:\n"
    "- Do NOT add nikkud (vowel points) to Hebrew text. "
    "Write Hebrew words without any diacritical marks.\n"
    "- Preserve the natural RIGHT-TO-LEFT word order of Hebrew text. "
    "The first word in the title should be the rightmost word as printed.\n"
    "- Use null for any field you truly cannot read. "
    "Do NOT guess or hallucinate \u2014 if the text is unclear, return null.\n"
    "- Decorative or ornamental letters are still Hebrew letters \u2014 "
    "read them carefully even if stylized.\n"
    "- Give every value in the original Hebrew script (without nikkud), "
    "except title_romanized and author_romanized, which use Latin script."
)


def _output_config():
    """The response format, and the effort unless ``OCR_EFFORT`` is
    ``none``."""
    config = {"format": {"type": "json_schema", "schema": OCR_RESPONSE_SCHEMA}}
    if settings.OCR_EFFORT != "none":
        config["effort"] = settings.OCR_EFFORT
    return config


def extract_metadata_from_image(image_bytes):
    """Read a title page image and return its bibliographic metadata.

    Args:
        image_bytes: Raw image bytes (JPEG or PNG).

    Returns:
        A 2-tuple ``(metadata, usage)``.

        ``metadata`` is a dict holding every key in ``OCR_FIELDS``, each
        value a string or None. A page the model could read nothing from
        comes back with every value None: that is a reading, and what to
        do with an empty one is the caller's decision. None is returned
        when the model answered without a reading \u2014 a refusal, a reply
        cut short, one that broke the schema, or one with no text in it
        \u2014 and the log names which.

        ``usage`` is a dict with ``model``, ``input_tokens`` and
        ``output_tokens``. Logging it is the caller's job, not this
        function's \u2014 see ``ingest.views.run_ocr``, which is what knows
        the scan and the user the call is billed against.

    Raises:
        OCRUnavailable: the model gave no answer. The service is not set
            up here, refused the request, or could not be reached.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        logger.error("ANTHROPIC_API_KEY not set")
        raise OCRUnavailable(NOT_SET_UP)

    model = os.environ.get("CLAUDE_MODEL") or "claude-sonnet-5-6"
    image_data = base64.standard_b64encode(image_bytes).decode("utf-8")

    try:
        # Not retried: each try can be charged, and the person who
        # asked is there to ask again.
        client = anthropic.Anthropic(
            api_key=api_key, timeout=OCR_TIMEOUT, max_retries=0
        )
        message = client.messages.create(
            model=model,
            max_tokens=8192,
            output_config=_output_config(),
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": image_data,
                            },
                        },
                        {
                            "type": "text",
                            "text": OCR_PROMPT,
                        },
                    ],
                }
            ],
        )
    except Exception as error:
        logger.exception("The Anthropic API gave no answer")
        raise _unavailable(error) from error

    # A response was received, so the call is billed regardless of what
    # follows below. ``message.model`` (not the requested alias) is what
    # actually ran, which is what a cost log should name.
    usage = {
        "model": message.model,
        "input_tokens": message.usage.input_tokens,
        "output_tokens": message.usage.output_tokens,
    }

    # The schema binds a finished answer only. A reply the model never
    # finished, declined to give, or could not hold to the schema
    # (``schema_enforcement_failed``) is outside it, and so is one that
    # stopped for any other reason.
    if message.stop_reason == "max_tokens":
        logger.error("OCR response was truncated at the token limit")
        return None, usage
    if message.stop_reason == "refusal":
        logger.error(
            "The OCR call refused the image: %s", message.stop_details
        )
        return None, usage
    if message.stop_reason != "end_turn":
        logger.error(
            "The OCR call ended without a reading (stop_reason=%s)",
            message.stop_reason,
        )
        return None, usage

    # The answer is the last text block: a thinking model's reasoning,
    # and any text it writes on the way, comes before it.
    texts = [block.text for block in message.content if block.type == "text"]
    text = texts[-1].strip() if texts else ""
    if not text:
        logger.error(
            "No text block in OCR response (stop_reason=%s)",
            message.stop_reason,
        )
        return None, usage

    try:
        return json.loads(text), usage
    except json.JSONDecodeError:
        logger.exception(
            "OCR response is not schema-constrained JSON: %.200s",
            text,
        )
        return None, usage
