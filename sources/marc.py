"""MARC record parser for SRU responses.

Extracts bibliographic metadata from MARCXML embedded in SRU envelopes,
handling both LC's 880-field pattern (alternate script in linked fields)
and NLI's pattern (Hebrew directly in primary fields like 245, 100).
"""

import json
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET

import mrrc

from catalog.relators import OWNERS, PUBLISHER, read_roles, unique
from catalog.utils import strip_marc_punctuation
from sources.sru import SRU_NS, parse_response, record_count

logger = logging.getLogger(__name__)

# --- Namespace handling ---

MARC_NS = "http://www.loc.gov/MARC21/slim"

# Register the MARC namespace so ET.tostring() uses the default namespace
# instead of ns0: prefix -- required for mrrc.xml_to_record() to parse correctly.
ET.register_namespace("", MARC_NS)

# Hebrew Unicode block range.
_HEBREW_RE = re.compile(r"[\u0590-\u05FF]")

# The invisible characters that steer text direction, Unicode's
# Bidi_Control: marks, embeddings, overrides and isolates.
_DIRECTION_MARK_RE = re.compile(
    r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)

# An OCLC number in 035 $a, after the prefixes that say it is one: the
# MARC code for OCLC, and the prefixes of OCLC's own records.
_OCLC_PREFIXES = r"\(OCoLC\)\s*(?:oc[mn]|on)?|oc[mn]|on"
_FROM_OCLC_RE = re.compile(rf"\s*(?:{_OCLC_PREFIXES})")
_OCLC_NUMBER_RE = re.compile(rf"(?:(?:{_OCLC_PREFIXES})\s*)?0*(\d+)")

# The C1 control range. MARC-8 brackets a leading article that sorting
# should skip between a non-sorting begin and end character, and those
# convert to U+0098 and U+009C. Browsers render the range as nothing, so
# a heading that carries it reads as though it had stray whitespace.
_C1_CONTROL_RE = re.compile(r"[\u0080-\u009F]")

# How the Unicode names of letters used in writing Latin script begin.
# The modifier letters are the half rings and apostrophes romanization
# uses for ayin and alef.
_LATIN_LETTER_NAMES = (
    "LATIN ",
    "FULLWIDTH LATIN ",
    "MODIFIER LETTER ",
    "FEMININE ORDINAL ",
    "MASCULINE ORDINAL ",
)

# The note a cataloger puts in 246 $i to say the variant title is a
# romanization: "Transliterated title:", "Title in Transliteration:".
_TRANSLITERATION_NOTE_RE = re.compile(r"translit", re.IGNORECASE)

# What ties a field to the 880 holding it in another script: "880-01" in
# the one, "245-01/(2/r" in the other. 00 is an 880 with no counterpart.
_LINKAGE_RE = re.compile(r"^(\d{3})-(\d\d)")
_NO_COUNTERPART = "00"

# The ISBD punctuation before each element of an area, by subfield. A
# catalog may leave it to be supplied.
_PUBLICATION_PUNCTUATION = {"a": " ; ", "b": " : ", "c": ", "}
_DESCRIPTION_PUNCTUATION = {"b": " : ", "c": " ; ", "e": " + "}
_EDITION_PUNCTUATION = {"b": " / "}
_ELEMENT_END_RE = re.compile(r"\s*[:;,+/\u060c\u061b]?\s*$")

# A mark between a title and what follows it, written at the end of the
# one or the start of the other: ":" before a subtitle, "=" before the
# title in another language, ";" or "." before another title.
_TITLE_SET_OFF_RE = re.compile(r"[:;=/,.]\s*\n|\n\s*[:;=/,.]")

# How a catalog says that it has no place or no publisher to give: in
# words, as RDA has it, or with the abbreviations of AACR2 and of German,
# Hebrew and Yiddish cataloging. Each stands for the whole of a subfield,
# and an abbreviation has its periods or its gershayim, so that
# "S.N. Adler" and a publisher called SN are names. Catalogs write many
# marks for the gershayim: the National Library of Israel has חמו/ל.
_NOT_KNOWN = (
    r".*\bnot identified",
    r".*\bnicht ermittelbar",
    r".*\bלא ידוע",
    r"(?:(?:place|publisher|name|location) .*)?unknown",
    # Sine loco, sine nomine. Some records have the first in $b.
    r"s\. ?[ln]",
    # Ohne Ort, ohne Verlag.
    r"o\. ?[ov]",
    r"ohne (?:orts|verlags)angabe",
    # "Lacking", alone or with what is lacking: the place, the publisher
    # (short, in Hebrew letters and romanized), the printer's name.
    r"חסר(?: (?:מקום|מוציא|שם).*)?",
    r"ח\W*מו\W+ל",
    r"[ḥh]\. ?mo\. ?l",
    r"בלי שם ה?מדפיס",
    # Yiddish for "without a publisher", and romanized.
    r"אפ\W+ג",
    r"o\. ?fg",
)
# Short for "place lacking". In $b the same letters are a person's
# initials.
_NO_PLACE = r"ח\W+מ"
_NOT_KNOWN_RE = {
    code: re.compile(rf"\W*(?:{'|'.join(forms)})\W*", re.IGNORECASE)
    for code, forms in (("a", (*_NOT_KNOWN, _NO_PLACE)), ("b", _NOT_KNOWN))
}

_CLOSING = {"[": "]", "(": ")"}
_OPENING = {"]": "[", ")": "("}
_PARENTHESIZED_RE = re.compile(r"\([^()]*\)")

# A series title that is nothing but what introduces a number: "#", or
# the semicolon ISBD puts between the two, in "; 134".
_NO_SERIES_TITLE_RE = re.compile(r"\W*(?:;.*)?")

# A code in MARC's list of languages. A record can have three blanks
# instead, for no information, or "|||" for no attempt to code.
_LANGUAGE_CODE_RE = re.compile(r"[a-z]{3}")

# How the Deutsche Nationalbibliothek enters a period at the end of a
# chain of subjects: ":z Geschichte 1985-1995". The marker is part of its
# input format and is left in some of the headings it makes by machine.
_CHAIN_PERIOD_RE = re.compile(r":z\s")

# The 5XX notes that describe the edition, and so any copy of it. The
# rest are about the holding library: access and use (506, 540), how it
# got its copy and from whom (541, 561), that copy's binding and repair
# (562, 563, 583), where the originals are (535), its own reproduction
# (533), how to cite or find its archives (524, 544, 555), how its
# record was made (588), and the local notes (59X). 520 is the summary.
_EDITION_NOTES = (
    "500",
    "501",
    "502",
    "504",
    "505",
    "508",
    "511",
    "513",
    "515",
    "516",
    "518",
    "521",
    "522",
    "525",
    "530",
    "534",
    "538",
    "545",
    "546",
    "547",
    "550",
    "556",
    "580",
    "581",
    "586",
)
# Control subfields, which hold links and identifiers rather than words:
# the vocabulary ($2), the institution ($5), linkage ($6, $8), language
# ($9), addresses ($u) and authority numbers ($0, $1, $7, $w, $x, $z).
_NOTE_CONTROL_CODES = frozenset("012567890uwxz")

# The headings a record is entered under (1XX), and the others it is
# traced to (7XX): people, organizations and meetings alike.
_MAIN_NAMES = ("100", "110", "111")
_ADDED_NAMES = ("700", "710", "711")
_SUBJECTS = ("600", "610", "611", "630", "650", "651")

# The parts of each kind of heading, by the last two digits of its tag,
# and the punctuation that sets each off from what comes before it. A
# catalog may leave the punctuation to be supplied: the Library of
# Congress and the National Library of Israel write most of it in, the
# Deutsche Nationalbibliothek none.
_PERSON, _BODY, _MEETING = "00", "10", "11"
_TITLE_PARTS = dict.fromkeys("tnpklfmors", ". ")
_HEADING_PARTS = {
    _PERSON: {"a": " ", "b": " ", "c": ", ", "q": " ", "d": ", "},
    _BODY: {"a": " ", "b": ". "},
    _MEETING: {"a": " ", "e": ". ", "q": ". "},
    "30": {"a": " ", "d": ", ", **_TITLE_PARTS},
    "50": {"a": " ", "b": ". ", "c": ", ", "d": ", "},
    "51": {"a": " ", "b": ". "},
}
# The number, date and place of a meeting, given together in brackets.
_MEETING_PARTS = "ndc"

# $v, $x, $y and $z subdivide a subject by form, topic, period and place.
# They read as LCSH displays them: "Jews -- Israel -- History".
_SUBDIVISIONS = dict.fromkeys("vxyz", " -- ")


# --- Public API ---


def extract_marc_records(xml_text: str) -> tuple[int, list[mrrc.Record]]:
    """Parse an SRU response envelope and yield mrrc Record objects.

    Returns a tuple of (total_hit_count, list_of_parsed_records).
    The hit count comes from ``<numberOfRecords>`` in the SRU envelope
    and may be larger than the number of records returned in one page.

    Whether the response is an answer at all is for the client that got
    it to say; one that is not has no records.
    """
    root = parse_response(xml_text)
    if root is None:
        return 0, []

    ns_sru = f"{{{SRU_NS}}}"
    ns_marc = f"{{{MARC_NS}}}"

    records: list[mrrc.Record] = []
    for record_data in root.findall(f".//{ns_sru}recordData"):
        marc_elem = record_data.find(f"{ns_marc}record")
        if marc_elem is None:
            continue

        _fill_leader(marc_elem)
        marc_xml_str = ET.tostring(marc_elem, encoding="unicode")
        try:
            parsed = mrrc.xml_to_record(marc_xml_str)
            records.append(parsed)
        except Exception:
            # One unparseable record in a response should not lose the
            # rest, but a silent skip hides a malformed SRU payload.
            logger.warning(
                "Skipping a record mrrc could not parse", exc_info=True
            )
            continue

    return record_count(root) or 0, records


def _fill_leader(record: ET.Element) -> None:
    """Put zeros where the leader of *record* leaves its two lengths
    blank, as K10plus does.

    They count the bytes of a record in its binary form and mean nothing
    in XML, where the format allows them to be blank. ``mrrc`` refuses
    the whole record.
    """
    leader = record.find(f"{{{MARC_NS}}}leader")
    if leader is None or not leader.text:
        return
    text = leader.text
    for start, end in ((0, 5), (12, 17)):
        if not text[start:end].strip():
            text = text[:start] + "0" * (end - start) + text[end:]
    leader.text = text


def strip_control_characters(text: str | None) -> str | None:
    """Remove C1 control characters (U+0080--U+009F) from *text*.

    The pair that shows up in catalog data is U+0098 and U+009C, the
    non-sorting delimiters wrapped around a leading article. They carry
    no meaning once a heading is out of its sort context, and no
    renderer displays them, so they are dropped on the way in.

    *text* is returned unchanged when it is None or empty.
    """
    if not text:
        return text
    return _C1_CONTROL_RE.sub("", text)


def strip_direction_marks(text: str | None) -> str | None:
    """Remove the marks that steer text direction from *text*.

    Catalogs put them beside punctuation in Hebrew and Arabic fields,
    and sometimes leave an embedding open at the end of a value. They
    are invisible, and the page sets the direction of each value itself.

    *text* is returned unchanged when it is None or empty.
    """
    if not text:
        return text
    return _DIRECTION_MARK_RE.sub("", text)


def has_hebrew(text: str | None) -> bool:
    """Return True if *text* contains any Hebrew characters (U+0590--U+05FF)."""
    if not text:
        return False
    return bool(_HEBREW_RE.search(text))


def non_latin_letters(text: str | None) -> int:
    """How many letters of *text* belong to a script other than Latin."""
    return sum(
        char.isalpha()
        and not unicodedata.name(char, "").startswith(_LATIN_LETTER_NAMES)
        for char in text or ""
    )


def _subfield_values(field: mrrc.Field, codes: list[str]) -> list[str]:
    """Return *field*'s values for *codes*, cleaned, in the order of *codes*.

    Every path that pulls text out of a data field goes through here, so
    a source that carries non-sorting delimiters is handled the same way
    whichever field it puts them in.
    """
    values: list[str] = []
    for code in codes:
        values.extend(
            strip_control_characters(value)
            for value in field.get_subfields(code)
        )
    return values


def get_field_value(
    record: mrrc.Record,
    tag: str,
    subfield_codes: list[str] | None = None,
) -> str | None:
    """Extract concatenated subfield values from a MARC field.

    For control fields (tags 001--009) the raw value is returned and
    *subfield_codes* is ignored: those fields are read by character
    position, so removing anything from them would shift the rest.  For
    data fields the requested subfield values are cleaned of control
    characters and joined with a single space.
    """
    if tag.startswith("00"):
        val = record.control_field(tag)
        return val if val else None

    field = record.get_field(tag)
    if field is None:
        return None

    if subfield_codes:
        parts = _subfield_values(field, subfield_codes)
        return " ".join(parts) if parts else None

    return strip_control_characters(str(field))


# An ISBN is ten or thirteen characters, digits with an optional X as the
# final check character. Hyphenation is presentational and varies between
# catalogs, so it is removed before comparison.
_ISBN_SHAPE_RE = re.compile(r"^\d{9}[\dXx]$|^\d{13}$")


def _split_isbn(value: str) -> tuple[str | None, str]:
    """Split *value* into an ISBN and whatever was written after it.

    Catalogs disagree about where a volume qualifier belongs. LC puts it
    in ``$q`` and leaves ``$a`` clean. NLI writes it into ``$a`` beside
    the number: ``9780827609426 (v. [1])``. Reading ``$a`` whole
    therefore yields an ISBN from one catalog and a string that is not
    one from the other, for the same book.

    The number is the first whitespace-delimited token, because no ISBN
    contains a space and every qualifier this has been seen with is
    separated by one. Anything after it is returned as written, minus
    the brackets catalogs wrap it in.

    Returns ``(None, "")`` when the leading token is not an ISBN, rather
    than guessing: a value that cannot be matched is worse than no value,
    because it looks like an identifier and never finds anything.
    """
    text = strip_control_characters(value) or ""
    head, _, tail = text.strip().partition(" ")
    compact = head.replace("-", "").replace(" ", "")
    if not _ISBN_SHAPE_RE.match(compact):
        return None, ""
    return compact.upper(), _unwrap(tail)


def _unwrap(text: str) -> str:
    """Remove one matched pair of enclosing brackets from *text*.

    A qualifier is written parenthesised -- ``(v. [1])`` -- and the
    parentheses are punctuation around the statement rather than part of
    it. The square brackets inside are not: in cataloging they mark a
    value the cataloger supplied rather than transcribed, so ``v. [1]``
    says something ``v. 1`` does not and both are kept as written.

    A colon at the end goes too. It is the mark ISBD puts before the
    price, which is in the next subfield: ``0156724006 :``.
    """
    text = text.rstrip(" :").strip()
    pairs = {"(": ")", "[": "]", "{": "}"}
    while len(text) >= 2 and pairs.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return text


# A uniform title names a work and, in $n and $p, the part of it in
# hand. For the material this catalog holds the part is usually a name
# rather than a number -- Pesahim, Rosh ha-shanah, פרה -- so both are
# kept as written rather than parsed into a position.
#
# $x is deliberately absent. In 6XX it is a topical subdivision and
# belongs to the heading; in 4XX and 8XX it is an ISSN. Reusing the
# subject codes here would append an identifier to a title.
_NAME_TITLE_PARTS = {
    "a": "work",
    "n": "part_number",
    "p": "part_name",
    "l": "language",
    "k": "form",
    "f": "date",
}


def _name_title(field: mrrc.Field, source: str) -> dict | None:
    """Read a uniform-title field into its labelled parts.

    Used for 130 and 240, which carry the work in the main entry, and
    for 730, which names a work the piece contains. All three share the
    structure, which is why a compilation naming five tractates and a
    volume that is one of them look alike to a reader and should look
    alike here.
    """
    parts = {
        name: strip_marc_punctuation(" ".join(_subfield_values(field, [code])))
        for code, name in _NAME_TITLE_PARTS.items()
    }
    parts = {k: v for k, v in parts.items() if v}
    if not parts.get("work"):
        return None
    parts["source"] = source
    return parts


def _uniform_title(record: mrrc.Record) -> dict | None:
    """The work this record is a manifestation of, if it says.

    130 is the main entry form, used when there is no 1XX author, which
    is the normal case for Talmud and Mishnah. 240 is the form used
    when a 1XX is present. A record has at most one of them.
    """
    for tag in ("130", "240"):
        field = record.get_field(tag)
        if field is not None:
            title = _name_title(field, tag)
            if title:
                return title
    return None


def _related_works(record: mrrc.Record) -> list[dict]:
    """Works this record names besides the one it is.

    730 is the added-entry uniform title and the most common
    set-bearing field in the surveyed corpus after the title itself.
    700 $t and 710 $t are the name-title forms of the same idea, used
    when the related work is entered under a person or a body.
    """
    works = [
        title
        for field in record.get_fields("730")
        if (title := _name_title(field, "730"))
    ]
    for tag in ("700", "710"):
        for field in record.get_fields(tag):
            if not _subfield_values(field, ["t"]):
                continue
            work = strip_marc_punctuation(
                " ".join(_subfield_values(field, ["t"]))
            )
            entry = {"work": work, "source": f"{tag}$t"}
            if name := _heading(field, tag, name_only=True):
                entry["entered_under"] = name
            part = strip_marc_punctuation(
                " ".join(_subfield_values(field, ["n", "p"]))
            )
            if part:
                entry["part_name"] = part
            works.append(entry)
    return works


def _variant_titles(record: mrrc.Record) -> list[dict]:
    """Titles the piece also goes by, from 246.

    NLI carries the cross-script variant here -- a Hebrew form against a
    romanized 245, or the reverse -- which is why the field is on rather
    more than half of its records and a seventh of LC's. $i holds the
    phrase a cataloger wrote to introduce it, such as "on the title page
    also", and is worth keeping: it says what kind of variant this is.
    """
    variants = []
    for field in record.get_fields("246"):
        title = strip_marc_punctuation(
            " ".join(_subfield_values(field, ["a"]))
        )
        if not title:
            continue
        entry = {"title": title}
        note = " ".join(_subfield_values(field, ["i"]))
        if note:
            entry["note"] = note
        part = " ".join(_subfield_values(field, ["n", "p"]))
        if part:
            entry["part_name"] = part
        variants.append(entry)
    return variants


def _host_item(record: mrrc.Record) -> dict | None:
    """The record this one is an analytic of, from 773.

    $t names the host and $g the part designation -- except where it
    carries neither. Older analytics link by $w control number alone,
    which points into a catalog rather than saying anything a reader can
    match on. That case is reported rather than skipped, because a
    record that says it belongs to something is evidence even when it
    does not say what.
    """
    field = record.get_field("773")
    if field is None:
        return None
    host = {}
    for code, name in (("t", "title"), ("g", "part"), ("w", "control_number")):
        value = strip_marc_punctuation(
            " ".join(_subfield_values(field, [code]))
        )
        if value:
            host[name] = value
    return host or None


def _series_is_traced(record: mrrc.Record) -> bool | None:
    """Whether a 490 says an authorized series heading should exist.

    First indicator 0 means the series is not traced: no 8XX added entry
    was made and the transcribed form is all there is. 1 means it is
    traced, and an 800, 810, 811 or 830 carries the authorized form.

    This is read rather than inferred from whether an 830 happens to be
    present, because the two can disagree and the disagreement is
    information. A record tracing a series it does not carry an 8XX for
    is one whose authorized form lives in an authority file this record
    did not bring; a record carrying an 830 while claiming not to trace
    is one where somebody added the heading and left the indicator
    behind. Neither is visible if the indicator is skipped.

    Returns None when there is no 490, or when its indicator is neither
    0 nor 1 -- blank indicators appear on older records, and guessing at
    them would invent a claim the cataloger did not make.
    """
    field = record.get_field("490")
    if field is None:
        return None
    return {"0": False, "1": True}.get(field.indicator1)


def _isbns(record: mrrc.Record) -> tuple[list[dict], list[str]]:
    """Return every ISBN on *record*, and the ones marked invalid.

    A single bibliographic record can stand for a whole set and carry one
    ``020`` per volume, so this reads every field rather than the first.
    Each entry keeps the volume qualifier alongside the number: both
    catalogs state which volume an ISBN belongs to, and that is evidence
    about the set rather than decoration on the identifier.

    ``$z`` holds a cancelled or invalid ISBN. It is kept separately
    because it is a fact about the record worth showing and is not
    something to match on.
    """
    valid: list[dict] = []
    invalid: list[str] = []
    for field in record.get_fields("020"):
        for raw in _subfield_values(field, ["a"]):
            number, inline = _split_isbn(raw)
            if number is None:
                continue
            stated = " ".join(_subfield_values(field, ["q"])).rstrip(" :")
            valid.append(
                {"value": number, "qualifier": (stated or inline).strip()}
            )
        for raw in _subfield_values(field, ["z"]):
            number, _ = _split_isbn(raw)
            if number is not None:
                invalid.append(number)
    return valid, invalid


def _linked_880(
    record: mrrc.Record,
    tag: str,
    subfield_codes: list[str],
) -> mrrc.Field | None:
    """The first 880 linked to *tag* that has any of *subfield_codes*.

    An 880 holds another field over again in a second script, and names
    that field in ``$6``: "245-01/(2/r" is the tag, an occurrence number
    and the script.
    """
    for f880 in record.get_fields("880"):
        linkage = f880.get_subfields("6")
        if (
            linkage
            and linkage[0].startswith(f"{tag}-")
            and _subfield_values(f880, subfield_codes)
        ):
            return f880
    return None


def _title_text(field: mrrc.Field, codes: list[str]) -> str:
    """The values of *codes* in a field of the title statement, read as
    a heading is, without the marks that steer text direction."""
    return " ".join(filter(None, map(_clean, _subfield_values(field, codes))))


def _title(field: mrrc.Field) -> str:
    """The title and subtitle in *field*, as "Title : subtitle".

    Most catalogs write the mark between the two. Where one leaves it to
    be supplied, as the Deutsche Nationalbibliothek and K10plus do, the
    two would run together, so it is put in.
    """
    title = _title_text(field, ["a"])
    rest = _title_text(field, ["b"])
    if not (title and rest):
        return title or rest
    set_off = _TITLE_SET_OFF_RE.search(f"{title}\n{rest}")
    return f"{title} {rest}" if set_off else f"{title} : {rest}"


def _title_fields(
    record: mrrc.Record,
) -> tuple[list[mrrc.Field], str | None]:
    """The fields holding the title statement, and the romanized title.

    The field transcribing the title from the item comes first.

    Where a 245 has a linked 880, the two are one title statement in two
    scripts. The one in the item's own script is the transcription and
    the one in Latin letters is the romanization, whichever field each
    is in: most catalogs romanize in 245, and a few records do it in the
    880.

    Without an 880 the 245 is the transcription. A title in another
    script then has a romanization only where a 246 is labelled as one.
    Other Latin-script 246s are parallel and cover titles, often in
    English, and say nothing about how the title is read.
    """
    main = record.get_field("245")
    if main is None:
        return [], None
    main_title = _title(main)
    linked = _linked_880(record, "245", ["a", "b"])
    if linked is not None:
        linked_title = _title(linked)
        difference = non_latin_letters(linked_title) - non_latin_letters(
            main_title
        )
        if difference > 0:
            return [linked, main], main_title or None
        if difference < 0:
            return [main, linked], linked_title
        return [main, linked], None

    if non_latin_letters(main_title):
        for variant in record.get_fields("246"):
            note = " ".join(_subfield_values(variant, ["i"]))
            title = _title(variant)
            if (
                title
                and _TRANSLITERATION_NOTE_RE.search(note)
                and not non_latin_letters(title)
            ):
                return [main], title
    return [main], None


def _subfield_text(field: mrrc.Field, leave_out=frozenset()) -> str:
    """Every subfield's value in the order given, but for *leave_out*."""
    values = (
        strip_control_characters(subfield.value).strip()
        for subfield in field.subfields()
        if subfield.code not in leave_out
    )
    return " ".join(filter(None, values))


def _transcribed(subfield: mrrc.Subfield) -> str:
    """A subfield as the catalog wrote it, without invisible characters."""
    value = strip_control_characters(subfield.value)
    return (strip_direction_marks(value) or "").strip()


def _isbd(
    field: mrrc.Field, codes: str, punctuation: dict, read=_transcribed
) -> str:
    """The field's *codes* as one ISBD area: "Place : Publisher, date".

    Each element is set off by its own punctuation whether or not the
    catalog wrote it in, and never by both. *read* gives the text of a
    subfield, or "" to leave it out.
    """
    area = ""
    for subfield in field.subfields():
        value = read(subfield) if subfield.code in codes else ""
        if not value:
            continue
        mark = punctuation.get(subfield.code, " ")
        if area and mark != " ":
            area = _ELEMENT_END_RE.sub("", area)
        area = f"{area}{mark}{value}" if area else value
    return area


def _linked_pairs(
    record: mrrc.Record, *tags: str
) -> list[tuple[str, mrrc.Field, mrrc.Field | None]]:
    """The record's fields with any of *tags*, and the 880 of each.

    Each is (tag, field, 880): an 880 gives a field over again in another
    script, and the two share an occurrence number in $6. One with no
    counterpart is a field of its own, and follows the rest.
    """
    linked, alone = {}, []
    for f880 in record.get_fields("880"):
        link = _LINKAGE_RE.match("".join(f880.get_subfields("6")[:1]))
        if not link or link[1] not in tags:
            continue
        if link[2] == _NO_COUNTERPART:
            alone.append((link[1], f880, None))
        else:
            linked[link[1], link[2]] = f880

    pairs = []
    for field in record.fields():
        if field.tag not in tags:
            continue
        link = _LINKAGE_RE.match("".join(field.get_subfields("6")[:1]))
        other = linked.pop((field.tag, link[2]), None) if link else None
        pairs.append((field.tag, field, other))
    unmatched = [(tag, f880, None) for (tag, _), f880 in linked.items()]
    return [*pairs, *unmatched, *alone]


def _in_own_script(record: mrrc.Record, *tags: str) -> list[mrrc.Field]:
    """The record's fields with any of *tags*, in the item's own script.

    Where a field has an 880, the one with more letters outside the Latin
    alphabet stands for both.
    """
    return [
        other
        if other is not None
        and non_latin_letters(_subfield_text(other))
        > non_latin_letters(_subfield_text(field))
        else field
        for _, field, other in _linked_pairs(record, *tags)
    ]


def _says_not_known(code: str, text: str | None) -> bool:
    form = _NOT_KNOWN_RE.get(code)
    return bool(form and form.fullmatch(_clean(text)))


def names_no_place(text: str | None) -> bool:
    """Whether *text*, as the $a of a 260 or 264, says only that the
    place of publication is not known."""
    return _says_not_known("a", text)


def names_no_publisher(text: str | None) -> bool:
    """Whether *text*, as the $b of a 260 or 264, says only that the
    publisher is not known."""
    return _says_not_known("b", text)


def _is_not_known(subfield: mrrc.Subfield) -> bool:
    """Whether a $a or $b says only that the place or publisher is not
    known."""
    return _says_not_known(subfield.code, subfield.value)


def _whole_brackets(text: str) -> str:
    """*text* with both halves of each of its brackets.

    Brackets around several subfields leave half of the pair in one and
    half in another: "[London :" and "Britons Pub. Co.]". Square ones mark
    what the cataloger supplied, so each value gets a pair of its own, as
    ISBD has it written. Parentheses around the whole of a value are
    punctuation, and are left out.
    """
    body = strip_marc_punctuation(text)
    if not body:
        return text
    before, after = "", ""
    for char in body:
        if char in _CLOSING:
            after = _CLOSING[char] + after
        elif after and char == after[0]:
            after = after[1:]
        elif char in _OPENING:
            before = _OPENING[char] + before
    whole = f"{before}{body}{after}"
    if _PARENTHESIZED_RE.fullmatch(whole):
        whole = whole[1:-1].strip()
    return text.replace(body, whole, 1)


def _place_or_publisher(subfield: mrrc.Subfield) -> str:
    """The place in a $a or the publisher in a $b, or "" for one that is
    not known."""
    if _is_not_known(subfield):
        return ""
    return _whole_brackets(_clean(subfield.value))


def _publication(record: mrrc.Record) -> dict:
    """Where, by whom and when the book was published.

    All of it is read from one field: the 264 for publication (second
    indicator 1), or the 260, or failing both a 264 for who produced,
    distributed or manufactured it. A copyright date (4) comes last.

    Most catalogs romanize that field, and its 880 has the statement as
    printed, in the item's own script. An 880 linked to nothing can only
    be the same statement, since a record makes one.

    A place or publisher that the field says is not known is left out, and
    none is looked for elsewhere. The statement then goes with the record,
    to say so in the catalog's words.
    """

    def preference(pair):
        tag, field, _ = pair
        if field.tag == "880":
            return 4
        if tag == "260":
            return 1
        return {"1": 0, "4": 3}.get(field.indicator2, 2)

    pairs = sorted(_linked_pairs(record, "260", "264"), key=preference)
    unlinked = next((f880 for _, f880, _ in pairs if f880.tag == "880"), None)
    for _, field, linked in pairs:
        if not any(_subfield_values(field, ["a", "b", "c"])):
            continue
        other = linked or unlinked
        statement, printed = (
            _isbd(each, "abc", _PUBLICATION_PUNCTUATION) if each else ""
            for each in (field, other)
        )
        if non_latin_letters(printed) <= non_latin_letters(statement):
            left_out = any(map(_is_not_known, field.subfields()))
            printed = statement if left_out else None
        return {
            "publishers": _publishers(field),
            "place": (
                _isbd(
                    field, "a", _PUBLICATION_PUNCTUATION, _place_or_publisher
                )
                or None
            ),
            # The date as printed, for display. The year a record sorts
            # and files by is the coded one in 008 (see ``coded_year``),
            # never this: $c carries Hebrew-calendar years, brackets,
            # ranges and corrections that no reading of its digits can
            # be trusted with.
            "date": " ".join(_subfield_values(field, ["c"])) or None,
            "publication_statement": printed,
        }
    return {
        "publishers": [],
        "place": None,
        "date": None,
        "publication_statement": None,
    }


def _publishers(field: mrrc.Field) -> list[dict]:
    """Each publisher in a publication field, and its place.

    A field can name several, each after the place or places it
    published from: "New York ; London : Schocken ; Jerusalem : Magnes".
    One with no place of its own shares the place before it, and one whose
    place is not known has none.
    """
    publishers: dict[str, str] = {}
    places: list[str] = []
    named = False
    for subfield in field.subfields():
        if subfield.code not in ("a", "b"):
            continue
        value = strip_marc_punctuation(_place_or_publisher(subfield))
        value = value.rstrip(" ;:")
        if subfield.code == "a":
            places = [value] if named else [*places, value]
            named = False
        else:
            if value:
                publishers.setdefault(value, " ; ".join(filter(None, places)))
            named = True
    return [
        {"name": name, "place": place} for name, place in publishers.items()
    ]


def _edition_notes(record: mrrc.Record) -> list[str]:
    """The notes that are about the edition, in the order given.

    $5 names the institution a note applies to, so a note carrying one
    is about that institution's copy whatever its tag.
    """
    notes = (
        _subfield_text(field, _NOTE_CONTROL_CODES)
        for field in _in_own_script(record, *_EDITION_NOTES)
        if not field.get_subfields("5")
    )
    return unique(filter(None, notes))


def oclc_number(value: str | None) -> str | None:
    """The OCLC number in *value*, as WorldCat writes it: the digits
    alone, without the zeros an "ocm" number is padded with.

    Catalogs write a prefix before it in 035 $a: the MARC code for OCLC,
    "(OCoLC)", the one OCLC's own records give the number's length by,
    "ocm", "ocn" or "on", or both. Returns None when *value* is not a
    number with those, or none of them, before it.
    """
    number = _OCLC_NUMBER_RE.fullmatch((value or "").strip())
    return number[1] if number else None


def _oclc(record: mrrc.Record) -> str | None:
    """The OCLC number in the first 035 that is OCLC's."""
    for field in record.get_fields("035"):
        for value in _subfield_values(field, ["a"]):
            if _FROM_OCLC_RE.match(value) and (number := oclc_number(value)):
                return number
    return None


def _clean(value: str | None) -> str:
    """One subfield's value, as a heading holds it.

    One name has to be one string, however a catalog encodes it. The
    marks that steer text direction are dropped, being invisible, and an
    accent the Deutsche Nationalbibliothek writes as a character of its
    own is joined to its letter.
    """
    text = strip_direction_marks(strip_control_characters(value)) or ""
    return unicodedata.normalize("NFC", " ".join(text.split()))


def _add_part(heading: str, mark: str, value: str) -> str:
    """*heading* with *value* after it, set off by *mark* unless the
    catalog wrote the punctuation in."""
    if not heading:
        return value
    written = {", ": ",", ". ": ".,;:-"}.get(mark)
    if written and (value.startswith("(") or heading[-1] in written):
        mark = " "
    return f"{heading}{mark}{value}"


def _add_meeting(heading: str, kind: str, parts: list[tuple[str, str]]) -> str:
    """*heading* with the number, date and place of a meeting after it:
    "Vatican Council (2nd : 1962-1965 : Vatican City)".

    A place alone is not a meeting of an organization. The National
    Library of Israel keeps codes of its own there.
    """
    if kind == _BODY and all(code == "c" for code, _ in parts):
        return heading
    values = [value for _, value in parts]
    if heading.endswith(",") or any("(" in value for value in values):
        return " ".join([heading, *values])
    return f"{heading} ({' : '.join(value.rstrip(' :,') for value in values)})"


def _heading(field: mrrc.Field, tag: str, name_only: bool = False) -> str:
    """The heading in a 1XX, 6XX or 7XX field, put together from the
    subfields that make up that kind of heading, in their order.

    Everything else in the field describes the heading rather than
    forming part of it: the person's role, the vocabulary it is from,
    control numbers, linkages. With *name_only* a name is read up to the
    title of a work by it, which the same field can go on to give.

    *tag* is the field's own, or the one an 880 stands for.
    """
    kind = tag[1:]
    parts = _HEADING_PARTS[kind]
    has_meeting = kind in (_BODY, _MEETING)
    is_name = has_meeting or kind == _PERSON
    heading, meeting, in_title = "", [], False

    for subfield in field.subfields():
        code, value = subfield.code, _clean(subfield.value)
        if not value:
            continue
        if has_meeting and not in_title and code in _MEETING_PARTS:
            meeting.append((code, value))
            continue
        if is_name and code in "tk":
            in_title = True
            if name_only:
                break
        if code in _SUBDIVISIONS and not name_only:
            mark = _SUBDIVISIONS[code]
        elif code == "g" and kind != _PERSON:
            mark = " "
            value = value if value.startswith("(") else f"({value})"
        elif in_title and code in _TITLE_PARTS:
            mark = _TITLE_PARTS[code]
        elif code in parts and not in_title:
            mark = parts[code]
        else:
            continue
        if meeting:
            heading = _add_meeting(heading, kind, meeting)
            meeting = []
        heading = _add_part(heading, mark, value)

    if meeting:
        heading = _add_meeting(heading, kind, meeting)
    return strip_marc_punctuation(heading)


def _names(record: mrrc.Record) -> list[dict]:
    """The people, organizations and meetings a record names, and what
    each did: the main entry, then the others in the catalog's order.

    ``name`` is in its own script. Where an 880 gives it in two,
    ``name_romanized`` is the one in Latin letters, whichever field each
    is in. A name given twice is one person, with the roles of both.

    Three kinds of added name are left out. One whose field has a $5 is
    about the copy in the library $5 names, as is one listed only for
    owning it. One listed only as the publisher is among the publishers.
    """
    names: list[dict] = []
    known: dict[str, dict] = {}
    pairs = _linked_pairs(record, *_MAIN_NAMES, *_ADDED_NAMES)
    for tag, field, other in sorted(
        pairs, key=lambda pair: pair[0] in _ADDED_NAMES
    ):
        # $e says what a person or body did, except in a meeting's
        # heading, where it is a committee and the role is in $j.
        terms = field.get_subfields("j" if tag[1:] == _MEETING else "e")
        stated = read_roles(terms, field.get_subfields("4"))
        roles = [role for role in stated if role not in OWNERS]
        if tag in _ADDED_NAMES and (
            field.get_subfields("5")
            or (stated and not set(roles) - {PUBLISHER})
        ):
            continue

        name = _heading(field, tag, name_only=True)
        romanized = _heading(other, tag, name_only=True) if other else ""
        if non_latin_letters(romanized) > non_latin_letters(name):
            name, romanized = romanized, name
        elif not non_latin_letters(name):
            romanized = ""
        if not name:
            continue

        entry = known.get(name) or known.get(romanized)
        if entry is None:
            entry = {"name": name, "name_romanized": romanized, "roles": []}
            names.append(entry)
        elif romanized and not entry["name_romanized"]:
            entry.update(name=name, name_romanized=romanized)
        entry["roles"] = unique([*entry["roles"], *roles])
        known.update({form: entry for form in (name, romanized) if form})
    return names


def _subject_headings(record: mrrc.Record) -> list[str]:
    """What the record is about: people, bodies, meetings, works, topics
    and places, each with its subdivisions, in the catalog's order.

    A record catalogued in two vocabularies at once carries the same
    heading twice, once per field, and only $2 tells them apart. It is
    given once.

    A period from a chain of subjects is left out. It dates the subjects
    before it and is not one itself: where it is coded as a period, it is
    in 648, which is not read here either.
    """
    return unique(
        heading
        for field in record.fields()
        if field.tag in _SUBJECTS
        and (heading := _heading(field, field.tag))
        and not is_chain_period(heading)
    )


def is_chain_period(heading: str | None) -> bool:
    """Whether a subject heading is a period from a chain of subjects,
    as the Deutsche Nationalbibliothek enters one: ":z Geschichte"."""
    return bool(heading and _CHAIN_PERIOD_RE.match(heading))


def names_no_series(title: str | None) -> bool:
    """Whether a series title is nothing but what introduces a number,
    such as "#" or "; 134"."""
    return bool(title and _NO_SERIES_TITLE_RE.fullmatch(title))


def _series_statement(
    record: mrrc.Record, tag: str
) -> tuple[str | None, str | None]:
    """The title and the volume in the first of the record's *tag* fields.

    One with nothing in the title's place but a number names no series.
    """
    title, volume = (
        value and _whole_brackets(value)
        for value in (get_field_value(record, tag, [code]) for code in "av")
    )
    if names_no_series(title):
        title = None
    return title, volume


def is_language_code(code: str | None) -> bool:
    """Whether *code* has the shape of a code in MARC's list of
    languages, rather than blanks or the fill character."""
    return bool(code and _LANGUAGE_CODE_RE.fullmatch(code))


def _language(record: mrrc.Record) -> str | None:
    """The code for the language of the text, from 008/35-37.

    Where that holds no code, it is the one in 041 $a, which codes the
    language of the text too. Of several there the first may be the main
    one or only the first in the alphabet, so none is taken. A second
    indicator of 7 means the code is from another list than MARC's.
    """
    code = (get_field_value(record, "008") or "")[35:38]
    if is_language_code(code):
        return code
    codes = [
        code
        for field in record.get_fields("041")
        if field.indicator2 != "7"
        for code in _subfield_values(field, ["a"])
    ]
    if len(codes) == 1 and is_language_code(codes[0]):
        return codes[0]
    return None


# How much of a coded year is known. A Date 1 of ``195u`` places the
# record in a decade and ``19uu`` in a century; the stored year is the
# first of that span.
YEAR, DECADE, CENTURY = "year", "decade", "century"

_DATE_1 = re.compile(r"(\d{4})|(\d{3})u|(\d{2})uu")


def coded_year(f008: str | None) -> tuple[int | None, str]:
    """The year in 008 Date 1, and how much of it is known.

    Date 1 is positions 07-10, four characters with ``u`` for each
    digit the cataloger could not supply. It is read as four positions,
    not for its digits: ``195u`` is the 1950s and ``0195`` the year 195,
    and a year before 1000 is written with leading zeros (``0950``,
    ``09uu``). Nothing here limits the range, since manuscripts are
    cataloged in the same records and their dates are real.

    Anything else -- ``uuuu``, blanks, the fill character, a malformed
    value, or the blank Date 1 that type of date ``b`` (B.C.) leaves --
    gives no year.
    """
    if not f008 or len(f008) < 11:
        return None, YEAR
    match = _DATE_1.fullmatch(f008[7:11])
    if match is None:
        return None, YEAR
    year, decade, century = match.groups()
    if year is not None:
        return int(year), YEAR
    if decade is not None:
        return int(decade) * 10, DECADE
    return int(century) * 100, CENTURY


def stored_control_field(source_marc: dict | None, tag: str) -> str | None:
    """A control field's value from a record stored as MARC-in-JSON."""
    if not source_marc:
        return None
    for entry in source_marc.get("fields", []):
        if isinstance(entry, dict) and isinstance(entry.get(tag), str):
            return entry[tag]
    return None


def parse_record(marc_record: mrrc.Record) -> dict:
    """Extract key bibliographic fields from an mrrc Record.

    Returns a dict with the following keys:

    - ``title`` -- $a + $b of the title statement in the item's own
      script: the 245, or the 880 linked to it where the 245 is the
      romanization
    - ``title_romanized`` -- the same title in Latin letters, from
      whichever of those two fields holds it, or from a 246 labelled as
      a transliteration
    - ``volume_part_number`` -- $n of the title statement, the
      designation of a part within the title ("Volume 2", "Bd. 4, T. 2")
    - ``volume_part_title`` -- $p of the title statement, the name of
      that part ("Sefer Mishpatim")
    - ``statement_of_responsibility`` -- $c of the title statement,
      transcribed as the cataloger wrote it
    - ``authors`` -- the people, organizations and meetings in 1XX and
      7XX, each a dict of its ``name`` in full, ``name_romanized`` where
      the record gives both scripts, and ``roles`` as MARC relator codes
    - ``publishers`` -- from 260 or 264, each a dict of its ``name`` and
      its ``place``, without any that the field says is not known
    - ``place`` -- the places in that field, likewise
    - ``date`` -- the date in that field, as printed
    - ``publication_statement`` -- place, publisher and date in the
      item's own script, from the 880 linked to that field, where the
      field romanizes them; or from the field itself, where it says that
      the place or the publisher is not known
    - ``edition`` -- list of 250 statements, in the item's own script
    - ``physical_description`` -- list of 300 statements
    - ``summary`` -- list of 520 summaries
    - ``catalog_notes`` -- list of the 5XX notes about the edition,
      without those about the holding library's copy or its record
    - ``language`` -- from 008 positions 35--37, or 041$a where those
      hold no code
    - ``isbn`` -- from 020$a
    - ``subjects`` -- list of the headings in 600, 610, 611, 630, 650 and
      651, each with its subdivisions, deduplicated
    - ``series_title`` -- 830$a preferred over 490$a
    - ``series_volume`` -- 830$v preferred over 490$v
    - ``series_title_transcribed``, ``series_volume_transcribed`` -- the
      490 forms, kept alongside
    - ``series_traced`` -- the 490 first indicator, or None
    - ``series_issn`` -- 830$x or 490$x
    - ``uniform_title`` -- the work, from 130 or 240, with its part
    - ``related_works`` -- works named in 730, 700$t and 710$t
    - ``variant_titles`` -- 246, where NLI carries the other script
    - ``host_item`` -- 773, the analytic's pointer at its host
    - ``source_marc`` -- the whole record as MARC-in-JSON, uncleaned

    Every value above except ``source_marc`` is cleaned for display.
    ``source_marc`` is the archival copy of what the catalog sent, so it
    is carried through exactly as received: it is the only record of the
    source document, and anything that later needs to re-derive a value
    has nothing else to read.
    """
    result: dict = {}

    # --- Title ---
    title_fields, romanized = _title_fields(marc_record)

    def title_part(*codes: str) -> str | None:
        for field in title_fields:
            value = _title_text(field, list(codes))
            if value:
                return value
        return None

    result["title"] = next(filter(None, map(_title, title_fields)), None)
    result["title_romanized"] = romanized

    # The rest of the title statement, in the title's own script where
    # the record gives it in two. A part only one field has is there
    # because it needed no second script: an English $c under a Yiddish
    # title is in the 245 alone, as the item prints it.
    #
    # $n designates a part of this title and $p names it; both are
    # repeatable, so a nested part ("Seder 1, Masekhet 2") arrives as
    # several subfields and is joined in the order the field carries
    # them. They are kept out of ``title`` so the part is a datum of its
    # own, which is what lets a display put it where a reader looks for
    # it.
    result["volume_part_number"] = title_part("n")
    result["volume_part_title"] = title_part("p")

    # $c is the statement of responsibility, transcribed from the item.
    # Where the 700 fields carry no $e relator term and no $4 relator
    # code -- common in LC copy -- it is the only place the record says
    # which contributor did what, so it is kept whole and unparsed.
    result["statement_of_responsibility"] = title_part("c")

    result["authors"] = _names(marc_record)
    result.update(_publication(marc_record))

    # --- Edition, physical description, summary and notes ---
    # Each is a list, one entry to a field, since all of them repeat.
    result["edition"] = [
        text
        for field in _in_own_script(marc_record, "250")
        if (text := _isbd(field, "ab", _EDITION_PUNCTUATION))
    ]
    result["physical_description"] = [
        text
        for field in marc_record.get_fields("300")
        if (text := _isbd(field, "abcefg", _DESCRIPTION_PUNCTUATION))
    ]
    result["summary"] = unique(
        text
        for field in _in_own_script(marc_record, "520")
        if (text := _subfield_text(field, _NOTE_CONTROL_CODES))
    )
    result["catalog_notes"] = _edition_notes(marc_record)

    # --- Language ---
    result["language"] = _language(marc_record)

    # --- ISBN ---
    isbns, invalid_isbns = _isbns(marc_record)
    result["isbns"] = isbns
    result["invalid_isbns"] = invalid_isbns
    # The first is not more authoritative than the rest; it is the one a
    # single-valued caller gets, and callers that care about the set read
    # ``isbns``.
    result["isbn"] = isbns[0]["value"] if isbns else None

    result["subjects"] = _subject_headings(marc_record)

    # --- LCCN (010$a) ---
    result["lccn"] = get_field_value(marc_record, "010", ["a"])

    result["oclc"] = _oclc(marc_record)

    # --- Classification ---
    # LC call number from 050$a + 050$b
    lc_call = get_field_value(marc_record, "050", ["a", "b"])
    result["lc_classification"] = lc_call

    # Dewey from 082$a
    dewey = get_field_value(marc_record, "082", ["a"])
    result["dewey_classification"] = dewey

    # --- Series ---
    authorized_title, authorized_volume = _series_statement(marc_record, "830")
    transcribed_title, transcribed_volume = _series_statement(
        marc_record, "490"
    )

    # The authorized form decides identity; the transcribed form is kept
    # because it is what is printed on the volume in hand. See
    # _series_is_traced for why both are read rather than one.
    result["series_title"] = authorized_title or transcribed_title
    result["series_volume"] = authorized_volume or transcribed_volume
    result["series_title_transcribed"] = transcribed_title
    result["series_volume_transcribed"] = transcribed_volume
    result["series_traced"] = _series_is_traced(marc_record)

    # The obsolete series statement. It generated its own added entry,
    # so it is closer in function to 830 than to 490, and it stands in
    # where neither is present. Rare -- one record in the surveyed
    # corpus, and none published before 1970 -- but free to read.
    if not result["series_title"]:
        result["series_title"], result["series_volume"] = _series_statement(
            marc_record, "440"
        )

    # $x is the ISSN in a series field. The only assigned identifier
    # anywhere in the set problem, and nearly absent: six records of
    # 1,027, because ISSN is assigned to continuing resources and a
    # multipart monograph is not one. Decisive when present, useless as
    # a filter.
    result["series_issn"] = get_field_value(
        marc_record, "830", ["x"]
    ) or get_field_value(marc_record, "490", ["x"])

    # --- What the record says about the work, beyond its own title ---
    result["uniform_title"] = _uniform_title(marc_record)
    result["related_works"] = _related_works(marc_record)
    result["variant_titles"] = _variant_titles(marc_record)
    result["host_item"] = _host_item(marc_record)

    # --- Source record ---
    result["source_marc"] = record_to_marcjson(marc_record)

    return result


def record_from_marcjson(source_marc: dict) -> mrrc.Record:
    """The record ``record_to_marcjson`` was given, from what it made."""
    entries = [{"leader": source_marc["leader"]}, *source_marc["fields"]]
    return mrrc.marcjson_to_record(json.dumps(entries, ensure_ascii=False))


def record_to_marcjson(marc_record: mrrc.Record) -> dict:
    """Convert an mrrc Record to a MARC-in-JSON dict.

    MARC-in-JSON carries the whole record: the leader as a string, and
    every field as a single-key object in an ordered list, so a repeated
    tag stays repeated and field order survives.  Control fields hold
    their value directly; data fields hold their two indicators and an
    ordered list of subfields.

    The result is JSON-serializable and suitable for a JSONField.
    ``record_from_marcjson`` is the way back.

    Nothing is cleaned or normalized here.  This is the archival copy of
    what the catalog sent, and the cleaning that display needs happens
    on the extraction path instead.
    """
    leader = ""
    fields: list[dict] = []
    for entry in json.loads(marc_record.to_marcjson()):
        if "leader" in entry:
            leader = entry["leader"]
        else:
            fields.append(entry)
    return {"leader": leader, "fields": fields}
