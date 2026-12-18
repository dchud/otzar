"""Utility functions for catalog data cleaning."""

import re

# Abbreviations where a trailing period should be preserved.
_ABBREVIATIONS = frozenset(
    {
        "Jr",
        "Sr",
        "Inc",
        "Ltd",
        "ed",
        "Rev",
        "Dr",
        "Mr",
        "Mrs",
        "Ms",
        "Prof",
        "Vol",
        "vol",
        "No",
        "no",
        "Dept",
        "dept",
        "Assn",
        "Bros",
        "Co",
        "Corp",
        "Dist",
        "Div",
        "Est",
        "Gen",
        "Gov",
        "Sgt",
        "St",
        "Univ",
        "etc",
    }
)

# The left-to-right and right-to-left marks. Catalogs put them beside
# punctuation in Hebrew and Arabic fields, at the end of a value as well
# as inside it. They are invisible and are not whitespace.
_MARKS = "\u200e\u200f"
_LEADING_BLANK_RE = re.compile(rf"^[\s{_MARKS}]+")
_TRAILING_BLANK_RE = re.compile(rf"[\s{_MARKS}]+$")

# Pattern for trailing MARC delimiters: " :", " ;", " /", " =",
# trailing ","
_TRAILING_DELIMITERS_RE = re.compile(rf"\s[\s{_MARKS}]*[;:/=]$|,$")


def _trim_end(text: str) -> str:
    return _TRAILING_BLANK_RE.sub("", text)


def strip_marc_punctuation(value: str | None) -> str:
    """Strip common trailing MARC punctuation from a field value.

    Removes:
    - Leading/trailing whitespace and directional marks
    - Trailing ` :`, ` ;`, ` /`, ` =`, `,`
    - Trailing `.` unless it follows:
      - A single uppercase letter (initial, e.g. "John A.")
      - A known abbreviation (Jr., Sr., Inc., etc.)
      - An ellipsis (...)

    Returns an empty string for None or empty input.
    """
    if not value:
        return ""

    text = _LEADING_BLANK_RE.sub("", _trim_end(value))
    if not text:
        return ""

    # Strip trailing MARC delimiters (may need multiple passes for edge cases
    # like "value , :" though that's unlikely in practice).
    text = _trim_end(_TRAILING_DELIMITERS_RE.sub("", text))

    # Handle trailing period, but preserve when it's meaningful.
    if text.endswith(".") and not text.endswith("..."):
        without_dot = text[:-1]
        last_word = without_dot.rsplit(None, 1)[-1] if without_dot else ""

        # Single uppercase letter = initial (e.g. "J.")
        if len(last_word) == 1 and last_word.isupper():
            return text

        # Known abbreviation
        if last_word in _ABBREVIATIONS:
            return text

        # Otherwise strip the trailing period
        text = _trim_end(without_dot)

    return text
