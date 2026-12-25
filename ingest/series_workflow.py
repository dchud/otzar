"""Series detection and volume management workflow.

Provides helpers for identifying series information in parsed MARC data,
matching against existing Series records, and creating SeriesVolume entries
(including gap placeholders for volumes not yet held).

Volume designations are normalized to Arabic digits so that records
writing the same volume differently can be matched to each other.
"""

import logging
import re

from catalog.models import Record, Series, SeriesVolume
from catalog.utils import strip_marc_punctuation
from ingest.authority import normalize_for_comparison

logger = logging.getLogger(__name__)


def _series_forms(parsed_record: dict) -> set[str]:
    """The series title as the record states it, in both forms.

    830 carries the authorized heading and 490 what was printed on the
    volume. Either is the record's own statement of the series, so both
    are read: if one of them names the work, the record has said so.
    """
    forms = [
        parsed_record.get("series_title"),
        parsed_record.get("series_title_transcribed"),
    ]
    return {
        normalized
        for form in forms
        if (
            normalized := normalize_for_comparison(
                strip_marc_punctuation(form)
            )
        )
    }


def _works_named(parsed_record: dict) -> set[str]:
    """Every work this record names, normalized for comparison.

    130 and 240 name the work the record is a manifestation of; 730,
    700 $t and 710 $t name works it contains or relates to. All of them
    are uniform-title positions, which is to say positions a cataloger
    puts works in.
    """
    works = []
    uniform_title = parsed_record.get("uniform_title") or {}
    if uniform_title.get("work"):
        works.append(uniform_title["work"])
    for related in parsed_record.get("related_works") or []:
        if related.get("work"):
            works.append(related["work"])
    return {
        normalized
        for work in works
        if (
            normalized := normalize_for_comparison(
                strip_marc_punctuation(work)
            )
        )
    }


def classify_series_statement(parsed_record: dict) -> str:
    """Read a series statement as a work in parts or a publisher's line.

    No subfield says which one a 490 or an 830 is, so this is inference
    from two signals, and each says what it assumes:

    **A series ISSN means the series is a continuing resource.** ISSN is
    assigned to continuing resources and a multipart monograph does not
    get one, so an ISSN in ``490 $x`` or ``830 $x`` says the cataloger
    filed this as an ongoing publication rather than a work with an end.
    It assumes the number was assigned and transcribed under that rule,
    which is the only reason to read any identifier. It appears on six
    records in a thousand, so it settles almost nothing -- but what it
    settles, it settles outright.

    **A series title that repeats a work the record names is that work
    seen twice.** ``490 $a Talmud Bavli`` beside ``130 $a Talmud Bavli.
    $p Pesahim`` is one work stated in two places, and a publisher's
    label never turns up in a uniform-title position because it is not a
    work. It assumes the record carries a 130, 240 or 730 at all, which
    about a third of NLI and LC records do.

    **Everything else is a publisher's line.** The default is the one
    that invents nothing: a work-set gets volume positions and gap
    placeholders, and a gap asserts that a volume exists and is missing.
    Asserting that wrongly about ArtScroll files hundreds of unrelated
    books into one sequence; declining to assert it about a real set
    costs a link a person can make in one action.

    Three signals are deliberately not read:

    - **The publisher's name.** ArtScroll is Mesorah Publications'
      imprint and neither name contains the other, so matching the
      series title against the publisher misses the case this exists to
      catch.
    - **A volume number.** ``Schriften des Institutum Judaicum in
      Berlin ; Nr. 38`` is numbered and is not a set anyone completes. A
      number says the publisher keeps a running count of its books, not
      that the books are one work.
    - **Breadth of subject.** It needs several records before it says
      anything, and then it says it about the series rather than about
      the record in hand.
    """
    if parsed_record.get("series_issn"):
        return Series.KIND_IMPRINT
    if _series_forms(parsed_record) & _works_named(parsed_record):
        return Series.KIND_WORK
    return Series.KIND_IMPRINT


def detect_series_from_marc(parsed_record: dict) -> dict | None:
    """Check parsed MARC data for series information.

    Expects the dict returned by ``sources.marc.parse_record``, which
    populates ``series_title``, ``series_volume`` and the fields
    ``classify_series_statement`` reads.

    Returns a dict with ``series_title``, ``series_volume`` and ``kind``
    keys, or None if no series information is present.
    """
    series_title = (parsed_record.get("series_title") or "").strip()
    series_volume = (parsed_record.get("series_volume") or "").strip()

    if not series_title:
        return None

    return {
        "series_title": series_title,
        "series_volume": series_volume,
        "kind": classify_series_statement(parsed_record),
    }


def find_matching_series(series_title: str) -> Series | None:
    """Find an existing Series matching *series_title*.

    Tries an exact title match first, then falls back to a normalized
    comparison across all Series records.
    """
    if not series_title:
        return None

    # Exact match
    exact = Series.objects.filter(title=series_title).first()
    if exact:
        return exact

    # Normalized comparison
    title_norm = normalize_for_comparison(series_title)
    for series in Series.objects.all():
        if normalize_for_comparison(series.title) == title_norm:
            return series

    return None


# Words that introduce a volume number rather than being part of it.
_VOLUME_WORDS = (
    "volume",
    "vol",
    "v",
    "band",
    "bd",
    "part",
    "pt",
    "number",
    "num",
    "no",
    "nr",
    "חלק",
    "ספר",
    "כרך",
    "כתב",
    "מהדורה",
)

# One counts only when a separator or a digit follows it, so the Roman
# numeral "VI" is read as six rather than as "v" plus "i".
_VOLUME_WORD_RE = re.compile(
    r"(?<!\w)(?:" + "|".join(_VOLUME_WORDS) + r")(?:\.\s*|\s+|(?=\d))",
    re.IGNORECASE,
)

# One letter and a period before a number abbreviates a word, such as
# chapter or copy, though C is also a hundred and V is five.
_ABBREVIATION_RE = re.compile(r"(?<!\w)[^\W\d]\.(?=\s*\d)")

_DIGITS_RE = re.compile(r"\d+")

# Well-formed Roman numerals only: "IIII" is rejected, "IV" is not.
_ROMAN_RE = re.compile(
    r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
)
_ROMAN_VALUES = {
    "I": 1,
    "V": 5,
    "X": 10,
    "L": 50,
    "C": 100,
    "D": 500,
    "M": 1000,
}

_GEMATRIA_UNITS = ("", "א", "ב", "ג", "ד", "ה", "ו", "ז", "ח", "ט")
_GEMATRIA_TENS = ("", "י", "כ", "ל", "מ", "נ", "ס", "ע", "פ", "צ")
_GEMATRIA_HUNDREDS = ("", "ק", "ר")

# Final letter forms carry the same numeric value as their plain forms.
_HEBREW_FINAL_FORMS = str.maketrans(
    {"ך": "כ", "ם": "מ", "ן": "נ", "ף": "פ", "ץ": "צ"}
)

# Geresh and gershayim mark a letter sequence as a numeral. Keyed data
# often substitutes the ASCII apostrophe and quotation mark.
_NUMERAL_MARKS = "׳״'\""

# Roman numerals and gematria are read no higher than this. Volume
# designations stay well below it, and a longer match is more likely a
# year or an ordinary word made of numeral letters.
_MAX_LETTER_VOLUME = 200


def _hebrew_numeral(value: int) -> str:
    """Spell *value* (1 through 200) the way gematria is written.

    Fifteen and sixteen are spelled 9+6 and 9+7 rather than 10+5 and
    10+6, whose letters spell a divine name. The same substitution
    applies within the hundreds, so 115 is 100+9+6.
    """
    tail = value % 100
    if tail == 15:
        letters = "טו"
    elif tail == 16:
        letters = "טז"
    else:
        letters = _GEMATRIA_TENS[tail // 10] + _GEMATRIA_UNITS[tail % 10]
    return _GEMATRIA_HUNDREDS[value // 100] + letters


# Built from the spelling rule so the exceptional forms live in one
# place. Sequences outside this table, including the divine-name
# spellings of fifteen and sixteen, are not read as numerals.
_GEMATRIA_VALUES = {
    _hebrew_numeral(value): value for value in range(1, _MAX_LETTER_VOLUME + 1)
}


def _roman_to_int(numeral: str) -> int:
    """Convert an uppercase, well-formed Roman numeral to an integer."""
    total = 0
    highest = 0
    for char in reversed(numeral):
        value = _ROMAN_VALUES[char]
        if value < highest:
            total -= value
        else:
            total += value
            highest = value
    return total


def _volume_token_value(token: str) -> int | None:
    """Read *token* as a volume number, or return None if it is not one.

    Arabic digits are tried first, then Roman numerals, then gematria.
    """
    token = token.strip(".,;:()[]{}<>-–—/\\")
    if not token:
        return None

    if _DIGITS_RE.fullmatch(token):
        value = int(token)
        return value if value > 0 else None

    upper = token.upper()
    if _ROMAN_RE.fullmatch(upper):
        value = _roman_to_int(upper)
        if 1 <= value <= _MAX_LETTER_VOLUME:
            return value
        return None

    letters = "".join(c for c in token if c not in _NUMERAL_MARKS)
    letters = letters.translate(_HEBREW_FINAL_FORMS)
    return _GEMATRIA_VALUES.get(letters)


def normalize_volume_number(raw: str | None) -> str:
    """Return the volume number in *raw* written as Arabic digits.

    Covers the three ways volume designations reach the catalog:
    Arabic digits ("v. 3"), Roman numerals ("vol. III"), and Hebrew
    gematria ("חלק ג"). A part title after a colon is dropped, so "ספר
    ג: משפטים" is volume 3. The number after a word such as "vol." or
    "כרך" is the one wanted, wherever it comes: "new ser., v. 3" is
    volume 3. Failing that it is the first token that reads as a number.

    Returns "" when *raw* is empty or holds no volume number; the caller
    gets no volume rather than a zero to mistake for one. A non-empty
    result is a positive integer with no leading zeros.
    """
    text = str(raw or "").split(":", 1)[0]

    after_words = (
        token
        for match in _VOLUME_WORD_RE.finditer(text)
        for token in text[match.end() :].split(None, 1)[:1]
    )
    others = _ABBREVIATION_RE.sub(" ", _VOLUME_WORD_RE.sub(" ", text)).split()
    for token in (*after_words, *others):
        value = _volume_token_value(token)
        if value is not None:
            return str(value)

    return ""


# The most volume positions one volume spec adds. More than any set a
# collection holds, and few enough that a slip of the keyboard does not
# make thousands of rows.
MOST_VOLUMES_ADDED = 500

# One part of a volume spec: a number, or a range of numbers.
_SPEC_PART_RE = re.compile(r"(\d+)(?:\s*-\s*(\d+))?")
_ALL_RE = re.compile(r"all\s+(\d+)", re.IGNORECASE)


class VolumeSpecRefused(ValueError):
    """A volume spec that is not numbers, or would add too many. Its
    message says why, as a page shows it."""


def _parse_volume_spec(volume_specs: str | list) -> list[str]:
    """The volume numbers a volume spec names, in the order it names
    them, each a positive integer in Arabic digits.

    Accepts a list of numbers (``[1, 2, 5]``), "all N" for volumes 1 to
    N, or numbers and ranges separated by commas: "1-13", "1, 3, 5",
    "1-5, 8". Raises :class:`VolumeSpecRefused` for anything else, for
    a range that runs down, and for more than
    :data:`MOST_VOLUMES_ADDED` volumes.
    """
    if isinstance(volume_specs, list):
        parts = [str(volume) for volume in volume_specs]
    elif every := _ALL_RE.fullmatch(str(volume_specs).strip()):
        parts = [f"1-{every[1]}"]
    else:
        parts = [part.strip() for part in str(volume_specs).split(",")]

    ranges = []
    for part in parts:
        numbers = _SPEC_PART_RE.fullmatch(part)
        if not numbers:
            raise VolumeSpecRefused(
                f"“{part}” is not a volume number. Write each as a number "
                "or a range of numbers, such as 1-13, all 8 or 1, 3, 5."
            )
        first = int(numbers[1])
        last = int(numbers[2] or first)
        if not 0 < first <= last:
            raise VolumeSpecRefused(
                f"“{part}” names no volume. Volumes are numbered from 1, "
                "and a range runs from the lower number to the higher."
            )
        ranges.append((first, last))

    if sum(last - first + 1 for first, last in ranges) > MOST_VOLUMES_ADDED:
        raise VolumeSpecRefused(
            f"That is more than {MOST_VOLUMES_ADDED} volumes. Add at most "
            f"{MOST_VOLUMES_ADDED} at a time."
        )
    return list(
        dict.fromkeys(
            str(number)
            for first, last in ranges
            for number in range(first, last + 1)
        )
    )


def create_series_volumes(
    series: Series,
    volume_specs: str | list,
    records: dict[str, Record] | None = None,
) -> list[SeriesVolume]:
    """Create SeriesVolume entries for *series*.

    *volume_specs* is parsed by ``_parse_volume_spec`` (accepts a list,
    numbers and ranges such as ``"1-13"`` or ``"1, 3, 5"``, or
    ``"all 8"``), which raises :class:`VolumeSpecRefused` before
    anything is made for one that names anything but volume numbers, or
    more than :data:`MOST_VOLUMES_ADDED` of them.

    *records* is an optional mapping of volume number string to Record.
    Volumes with a matching record are created with ``held=True``; volumes
    without are created with ``held=False`` (gap placeholders).

    Existing volumes for the same series/volume_number are skipped (not
    duplicated).

    A publisher's series gets nothing. A gap placeholder states that a
    particular volume exists and the collection does not hold it, and
    that is false of a line that has no determinate extent: nobody is
    missing volume 3 of ArtScroll.

    Returns the list of newly created SeriesVolume objects.
    """
    if not series.is_work_set:
        return []

    records = records or {}
    volume_numbers = _parse_volume_spec(volume_specs)

    created: list[SeriesVolume] = []
    for vol_num in volume_numbers:
        record = records.get(vol_num)
        held = record is not None

        sv, was_created = SeriesVolume.objects.get_or_create(
            series=series,
            volume_number=vol_num,
            defaults={"record": record, "held": held},
        )
        if was_created:
            created.append(sv)

    return created


def link_record_to_series(
    record: Record,
    series_title: str | None,
    series_volume: str | None = "",
    kind: str = Series.KIND_IMPRINT,
) -> SeriesVolume | None:
    """Place *record* in the series its 490/830 names.

    Finds or creates the Series and records that the record belongs to
    it. A work-set also gives it a position; a publisher's series does
    not, because there is no sequence for it to hold a place in.
    Membership is kept either way: the series statement is a fact about
    the book whichever kind it turns out to be, and somebody looking for
    what the collection holds of an imprint is asking a fair question.

    *kind* is what the incoming record's evidence says this series is.
    It settles the kind of a series being created and can raise an
    existing one from a publisher's line to a work-set, but never lowers
    one and never touches a kind a person set. Raising is one-directional
    because the work-set signal is a positive statement -- this series
    title names a work the record also names -- while its absence on the
    next record is not a statement against it: most records carry no
    uniform title at all.

    Returns the SeriesVolume when the record took a position, and None
    when it did not: no series title, a publisher's series, no volume
    number to place it by, or a position another record already holds.

    A series is identified by its title alone, normalized. The title is
    the only thing every volume of a set agrees on -- author, publisher,
    date and extent all vary volume by volume, and an edited set has a
    different author on every one -- so keying on anything else would
    produce a Series per record, which is the failure this avoids.
    Titles are compared with punctuation and case removed, because the
    punctuation belongs to the cataloger rather than to the set: one
    catalog writes "ArtScroll series ;" where another writes "ArtScroll
    series." The cost of title-only identity is that two unrelated sets
    sharing a generic name merge into one. That is visible on the series
    page and can be undone by editing; the opposite mistake, one set
    split across two rows, shows up nowhere.

    The stored title carries no transcribed punctuation, the same way
    the record's own fields do not. The volume designation is
    canonicalized to Arabic digits, so "v. 3", "vol. III" and "חלק ג"
    all name position 3 of the set rather than three positions.
    """
    title = strip_marc_punctuation(series_title)
    if not title:
        return None

    series = find_matching_series(title)
    if series is None:
        series = Series.objects.create(title=title, kind=kind)
    elif (
        kind == Series.KIND_WORK
        and series.kind == Series.KIND_IMPRINT
        and series.kind_source == Series.SOURCE_IMPORTED
    ):
        series.kind = Series.KIND_WORK
        series.save(update_fields=["kind"])

    record.series.add(series)

    if not series.is_work_set:
        return None

    # A record holds one position in a series. Re-confirming the same
    # candidate, or confirming it under a differently written volume
    # designation, must not add a second.
    existing = SeriesVolume.objects.filter(
        series=series, record=record
    ).first()
    if existing is not None:
        return existing

    volume_number = normalize_volume_number(series_volume)
    if not volume_number:
        return None

    occupant = SeriesVolume.objects.filter(
        series=series, volume_number=volume_number
    ).first()
    if occupant is not None:
        if occupant.record_id is not None:
            # (series, volume_number) is unique, so the position cannot
            # hold both. The record stays in the set without a position,
            # which is the honest answer when two records claim one
            # place in it.
            logger.warning(
                "Series %s volume %r already held by record %s; "
                "leaving record %s unplaced",
                series.pk,
                volume_number,
                occupant.record_id,
                record.pk,
            )
            return None
        # A gap placeholder for a volume not yet held. Fill it.
        occupant.record = record
        occupant.held = True
        occupant.save(update_fields=["record", "held"])
        return occupant

    return SeriesVolume.objects.create(
        series=series,
        record=record,
        volume_number=volume_number,
        held=True,
    )
