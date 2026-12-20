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

# Abbreviations that end a physical description: "xv, 323 p."
_DESCRIPTION_ABBREVIATIONS = _ABBREVIATIONS | {"p", "pp", "v", "ill", "col"}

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


def strip_marc_punctuation(
    value: str | None, abbreviations: frozenset[str] = _ABBREVIATIONS
) -> str:
    """Strip common trailing MARC punctuation from a field value.

    Removes:
    - Leading/trailing whitespace and directional marks
    - Trailing ` :`, ` ;`, ` /`, ` =`, `,`
    - Trailing `.` unless one of those came after it, which makes it part
      of the last word ("Brooklyn, N.Y. :"), or it follows:
      - A single uppercase letter (initial, e.g. "John A.")
      - One of *abbreviations* (Jr., Sr., Inc., etc.)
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
    text, delimiters = _TRAILING_DELIMITERS_RE.subn("", text)
    text = _trim_end(text)

    # Handle trailing period, but preserve when it's meaningful.
    if not delimiters and text.endswith(".") and not text.endswith("..."):
        without_dot = text[:-1]
        last_word = without_dot.rsplit(None, 1)[-1] if without_dot else ""

        # Single uppercase letter = initial (e.g. "J.")
        if len(last_word) == 1 and last_word.isupper():
            return text

        # Known abbreviation
        if last_word in abbreviations:
            return text

        # Otherwise strip the trailing period
        text = _trim_end(without_dot)

    return text


def description_text(candidate: dict) -> dict[str, str]:
    """The descriptive fields of a Record, from what the parser read.

    The parser gives a list of statements for each field that repeats,
    and the record holds them one to a line. Notes and summaries are
    sentences, so they keep the punctuation they end with.
    """

    def lines(name, clean=str.strip):
        return "\n".join(filter(None, map(clean, candidate.get(name) or [])))

    def description(text):
        return strip_marc_punctuation(text, _DESCRIPTION_ABBREVIATIONS)

    return {
        "publication_statement": strip_marc_punctuation(
            candidate.get("publication_statement")
        ),
        "edition": lines("edition", strip_marc_punctuation),
        "physical_description": lines("physical_description", description),
        "summary": lines("summary"),
        "catalog_notes": lines("catalog_notes"),
    }


def filed_under(model, defaults=None, **heading):
    """The *model* row with this heading, made with *defaults* if there
    is none.

    Two rows can share a heading: two people of one name, or two
    publishers. A record that gives only the heading cannot say which is
    meant, and goes under the one entered first.
    """
    found = model.objects.filter(**heading).order_by("pk").first()
    return found or model.objects.create(**heading, **(defaults or {}))
