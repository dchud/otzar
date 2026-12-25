"""Normalization of bibliographic values for catalog matching.

Pure string functions with no network or database access. They take a
value as it arrives from OCR or from a MARC field and return the form
used to build a query or to compare against a catalog record.
"""

import re
import unicodedata

from catalog.utils import strip_marc_punctuation

# Corporate forms dropped from the end of a publisher name. Catalog
# publisher indexes hold the trade name, so an exact-phrase query that
# carries the legal suffix matches nothing: NLI returns two records for
# `alma.publisher="Mesorah Publications"` and none for
# `alma.publisher="Mesorah Publications, Ltd."`.
#
# The list is deliberately short. "Co." and "Corp." are left out
# because they are usually attached to the name by an ampersand
# ("W. W. Norton & Co."), and removing them leaves a dangling
# conjunction that matches worse than the full string. A single
# trailing period is matched separately, so entries carry no period of
# their own beyond the internal ones.
_CORPORATE_SUFFIXES = (
    "Incorporated",
    "Limited",
    "GmbH",
    "L.L.C",
    "Ltd",
    "LLC",
    "LLP",
    "PLC",
    "Pty",
    "Inc",
    "S.A",
    "N.V",
    "B.V",
)

# The Hebrew for "Ltd.", with whichever mark it is written.
_HEBREW_LIMITED = "בע(?:[\"“”״]|['‘’׳]{2})?מ"

# A trailing corporate form, with any comma or whitespace introducing
# it and an optional abbreviating period.
_CORPORATE_SUFFIX_RE = re.compile(
    r"[,\s]*\b(?:"
    + "|".join((*map(re.escape, _CORPORATE_SUFFIXES), _HEBREW_LIMITED))
    + r")\.?\s*$",
    re.IGNORECASE,
)


def normalize_publisher(value: str | None) -> str:
    """Return the trade form of a publisher name.

    Strips trailing MARC display punctuation and trailing corporate
    suffixes (Ltd, Inc, LLC, GmbH and the like), repeating until
    neither applies, so a name carrying both -- "Mesorah Publications,
    Ltd. :" -- reduces to "Mesorah Publications".

    Names with no suffix and no display punctuation are returned
    unchanged, including non-Latin ones. Returns an empty string for
    None, empty, or whitespace-only input, and for a value that is
    nothing but a corporate suffix; callers treat that the same way
    they treat a missing value.
    """
    if not value:
        return ""

    text = strip_marc_punctuation(value)
    while True:
        reduced = strip_marc_punctuation(_CORPORATE_SUFFIX_RE.sub("", text))
        if reduced == text:
            return text
        text = reduced


# --- Tokens ---

# Marks that sit inside a word and are removed without splitting it:
# ASCII and typographic apostrophes and quotation marks, and the Hebrew
# geresh and gershayim, which title pages and catalogs write with
# either set. A gershayim marks an abbreviation (רש"י) or a year
# (תשע"ד) and a geresh a foreign sound (סולובייצ'יק); dropping the mark
# keeps the word whole, where splitting on it would leave fragments
# that match nothing on the other side.
_INNER_MARKS = frozenset("'\"‘’“”׳״")

# Character categories dropped after NFKD decomposition: nonspacing
# marks (niqqud, cantillation, the dot under ḥ) and modifier letters
# (the ʻ and ʼ that ALA-LC romanization uses for ayin and alef).
_DROPPED_CATEGORIES = frozenset({"Mn", "Lm"})


def match_words(value: str | None) -> list[str]:
    """Return the words of *value*, in order, in the form two sources
    can share.

    Decomposes to NFKD and drops combining marks and modifier letters,
    so pointed Hebrew matches unpointed and "ḥayim" matches "hayim";
    removes apostrophe-like marks inside words; casefolds; and splits
    on everything else, which takes care of MARC display punctuation,
    brackets, the maqaf, and Latin hyphens alike. Tokens of one
    character are dropped: they are initials and abbreviation
    fragments ("N.Y.", "A.Z.") and match nothing useful.

    Returns an empty list for None, empty, or all-punctuation input.
    """
    if not value:
        return []
    chars = []
    for char in unicodedata.normalize("NFKD", value):
        if char in _INNER_MARKS:
            continue
        if unicodedata.category(char) in _DROPPED_CATEGORIES:
            continue
        chars.append(char if char.isalnum() else " ")
    words = "".join(chars).casefold().split()
    return [word for word in words if len(word) > 1]


def match_tokens(value: str | None) -> frozenset[str]:
    """The words of *value* as :func:`match_words` gives them, for where
    their order does not matter."""
    return frozenset(match_words(value))


# --- Publishers ---

# Generic publishing words, in Hebrew and in the languages of the
# catalogs, that one side carries and the other drops: הוצאת (published
# by), דפוס (press), "Publications". :func:`normalize_publisher` removes
# the legal suffixes; these are the trade words that survive it.
PUBLISHER_NOISE = frozenset(
    {
        "הוצאת",
        "הוצאה",
        "בהוצאת",
        "הוצ",
        "דפוס",
        "בדפוס",
        "מדפיס",
        "ספרים",
        "ספרי",
        "יוצא",
        "לאור",
        "יל",
        "עי",
        "ושות",
        "publishing",
        "publishers",
        "publisher",
        "publications",
        "publication",
        "press",
        "books",
        "verlag",
        "editions",
        "edition",
        "co",
        "company",
        "house",
        "the",
        "and",
        "of",
    }
)


def publisher_words(value: str | None) -> str:
    """The words of a publisher's name that catalogs agree on.

    One catalog writes ח. וגשל, ח' וגשל and הוצאת ח. וגשל בע"מ for the
    same house, so the trade words, the legal form and the initials are
    left out, and what remains is וגשל. A name made of nothing else is
    kept whole.
    """
    words = normalize_publisher(value).split()
    telling = [
        word
        for word in words
        if (forms := match_words(word))
        and not PUBLISHER_NOISE.issuperset(forms)
    ]
    return " ".join(telling or words)


# --- Sets ---


def set_title(metadata: dict) -> str:
    """The title a catalog gives the whole Talmud that a volume belongs
    to, or "" for any other book.

    A volume's title page names its tractate, and the National Library
    of Israel often has one record for the set, which does not: its
    title is תלמוד בבלי, or מסכת ... מן תלמוד בבלי with the dots.
    """
    words = [
        *match_words(metadata.get("title")),
        *match_words(metadata.get("subtitle")),
    ]
    talmud = "תלמוד" in words or "התלמוד" in words
    if "ירושלמי" in words and (talmud or "מסכת" in words):
        return "תלמוד ירושלמי"
    # A volume of the Mishnah is a tractate too: משניות מסכת ברכות.
    mishnah = any(word.startswith(("משנה", "משניות")) for word in words)
    if "בבלי" in words and talmud or "מסכת" in words and not mishnah:
        return "תלמוד בבלי"
    return ""


# --- Years ---

# Years are read only from dates: a catalog's date of publication (260
# or 264 $c) and the date on a title page. Every number in a date is a
# Gregorian year, wherever it sits ("[985]", "c1999", "1994-2003"),
# except those the date shows to be something else: a Hebrew year in
# digits (5759, or 759 beside its 1999), a year with dashes for its
# unknown digits (199-, 19--), a century or a decade written with
# letters (18th, 1990s), and a number of one or two digits beside a
# longer one (a day, a month, the end of a range written short).
_NUMBER_RE = re.compile(r"(?<!\d)\d+(?!\d)")

# Digits a catalog supplies in brackets belong to the number they
# complete: "[5]759", "19[8]5".
_SUPPLIED_DIGITS_RE = re.compile(r"(?<=\d)\[(\d+)\]|\[(\d+)\](?=\d)")

# The dashes after a year with digits not known: "199-", "19--".
_UNKNOWN_DIGITS_RE = re.compile(r"-+(?!\d)")

# A Hebrew year in digits, with its thousands: 5759.
_HEBREW_DIGITS_RE = re.compile(r"(?<!\d)(5[2-9]\d\d|6000)(?!\d)")

_HEBREW_LETTERS = "א-ת"
_GEMATRIA_MARKS = "'\"‘’“”׳״"

# A year in gematria: a run of Hebrew letters carrying at least one
# geresh or gershayim (תרמ"ז, ה'תשפ"ה). The mark is what separates a
# year from a word -- שנת, "year", sums to 750 and carries none.
_HEBREW_YEAR_RE = re.compile(
    rf"[{_HEBREW_LETTERS}]+(?:[{_GEMATRIA_MARKS}][{_HEBREW_LETTERS}]*)+"
)

# Final forms count at their base value, as they do in years: תש"ן is
# 5750, not 6450.
_GEMATRIA = {
    "א": 1,
    "ב": 2,
    "ג": 3,
    "ד": 4,
    "ה": 5,
    "ו": 6,
    "ז": 7,
    "ח": 8,
    "ט": 9,
    "י": 10,
    "כ": 20,
    "ך": 20,
    "ל": 30,
    "מ": 40,
    "ם": 40,
    "נ": 50,
    "ן": 50,
    "ס": 60,
    "ע": 70,
    "פ": 80,
    "ף": 80,
    "צ": 90,
    "ץ": 90,
    "ק": 100,
    "ר": 200,
    "ש": 300,
    "ת": 400,
}

# Letters without their thousands are a year of Hebrew printing, which
# begins in the 1470s. Most shorter sums are abbreviations.
_HEBREW_YEAR_MIN = 5230
_HEBREW_YEAR_MAX = 6000

# A year that says which thousand it is in: ה'תש"ע, or ד'תתק"ץ in a
# manuscript. A mark after each letter makes a word, not a year.
_WITH_THOUSANDS_RE = re.compile(
    rf"([דה])['‘’׳]([{_HEBREW_LETTERS}]+(?:[\"“”״][{_HEBREW_LETTERS}])?)"
)

# The Hebrew year beginning in the autumn of Gregorian year N runs
# mostly through N+1, and that is the year the catalogs record.
_HEBREW_GREGORIAN_OFFSET = 3760


def _hebrew_year(token: str) -> int | None:
    """The year a run of Hebrew letters adds up to, or None for one that
    is not a year.

    A leading ה with more letters after it is the thousands even without
    its mark, because the letters of a year run from high to low and ה,
    worth five, could only come last. With no thousands the year is
    after 5000, as it is on the page.
    """
    if marked := _WITH_THOUSANDS_RE.fullmatch(token):
        year = 1000 * _GEMATRIA[marked[1]] + _sum(marked[2])
        return year if year <= _HEBREW_YEAR_MAX else None
    letters = [char for char in token if char in _GEMATRIA]
    if len(letters) > 1 and letters[0] == "ה":
        letters = letters[1:]
    year = 5000 + _sum(letters)
    return year if _HEBREW_YEAR_MIN <= year <= _HEBREW_YEAR_MAX else None


def _sum(letters) -> int:
    return sum(_GEMATRIA.get(char, 0) for char in letters)


def hebrew_year_to_gregorian(value: str | None) -> int | None:
    """Return the Gregorian year a gematria year names, or None.

    Reads תרמ"ז as 5647 and returns 1887; ה'תשפ"ה carries its
    thousands and returns 2025. It is the year a catalog gives;
    :func:`page_years` gives both years a Hebrew one covers.

    Returns None for anything that is not a year: a word without a
    geresh or gershayim, a sum too small to be a year of Hebrew printing
    (לפ"ק, the "small count" tag that follows a year, sums to 210), or
    empty input.
    """
    if not value:
        return None
    token = value.strip()
    if not _HEBREW_YEAR_RE.fullmatch(token):
        return None
    year = _hebrew_year(token)
    return year - _HEBREW_GREGORIAN_OFFSET if year else None


def _gregorian_years(text: str) -> frozenset[int]:
    """The Gregorian years in a date written in digits. See the rule
    above ``_NUMBER_RE``."""
    text = _SUPPLIED_DIGITS_RE.sub(lambda m: m[1] or m[2], text)
    found = list(_NUMBER_RE.finditer(text))
    longest = max((len(number[0]) for number in found), default=0)
    numbers = []
    for number in found:
        digits, after = number[0], text[number.end() :]
        dashes = _UNKNOWN_DIGITS_RE.match(after)
        if (
            _HEBREW_DIGITS_RE.fullmatch(digits)
            or (dashes and len(digits) + len(dashes[0]) == 4)
            or after[:1].isalpha()
            or len(digits) <= 2 < longest
        ):
            continue
        numbers.append(digits)
    years = {int(digits) for digits in numbers}
    # A Hebrew year without its thousands, 744, is 5744: the year that
    # begins in the autumn of 1983 and ends in 1984.
    return frozenset(
        int(digits)
        for digits in numbers
        if not (
            len(digits) == 3
            and {
                5000 + int(digits) - _HEBREW_GREGORIAN_OFFSET - before
                for before in (0, 1)
            }
            & years
        )
    )


def extract_years(value: str | None) -> frozenset[int]:
    """Return every year named in *value*, Gregorian and gematria alike.

    A catalog date arrives as "[1999]", "c1999", "[985]" or
    "1994-2003", and an NLI record may carry the year only as it was
    printed, "תרמ"ז.". Each year found is returned once, so "תשע"ד
    (2014)" is {2014}.

    Returns an empty set when no year can be read.
    """
    if not value:
        return frozenset()
    text = str(value)
    years = set(_gregorian_years(text))
    for token in _HEBREW_YEAR_RE.findall(text):
        year = hebrew_year_to_gregorian(token)
        if year is not None:
            years.add(year)
    return frozenset(years)


# A year typed or read without its mark: תשע, שנת תשע.
_UNMARKED_YEAR_RE = re.compile(rf"(?:ב?שנת\s+)?([{_HEBREW_LETTERS}]{{2,}})")


def _years_on_a_page(text: str) -> list[int]:
    """The Hebrew years in the date a title page gives."""
    years = [_hebrew_year(token) for token in _HEBREW_YEAR_RE.findall(text)]
    years += [int(year) for year in _HEBREW_DIGITS_RE.findall(text)]
    unmarked = _UNMARKED_YEAR_RE.fullmatch(text.strip())
    if unmarked:
        values = [_GEMATRIA[char] for char in unmarked[1].removeprefix("ה")]
        # The letters of a year run from high to low. Few words' do.
        if values == sorted(values, reverse=True):
            years.append(_hebrew_year(unmarked[1]))
    return [year for year in years if year]


def page_years(value: str | None) -> frozenset[int]:
    """Every Gregorian year that the date on a title page can be.

    A Hebrew year runs from one autumn to the next, so תש"ע is 2009 or
    2010. Where the page gives a Gregorian year too, that is the year.
    """
    text = value or ""
    return _gregorian_years(text) or frozenset(
        year - _HEBREW_GREGORIAN_OFFSET - before
        for year in _years_on_a_page(text)
        for before in (0, 1)
    )


def in_gregorian(value: str | None) -> str:
    """The date on a title page as Gregorian years, "2009 or 2010", or ""
    where it gives them itself or gives none."""
    if _gregorian_years(value or ""):
        return ""
    return " or ".join(map(str, sorted(page_years(value))))
