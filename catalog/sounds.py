"""A key for how a word sounds, which its other spellings share.

Hebrew and Yiddish reach Latin letters by several systems, so one name
is Chaim, Ḥayim, Haim and Hayyim. Two words with the same key are taken
to be one word spelled two ways.

In Latin letters, for words of four letters or more:

- ch, kh, ḥ and h are one sound. So are ts, tz and z; sh, sch and tch; f
  and ph; t and th; v and w; y and j; and k, q, ck and a hard c.
- A doubled letter is single.
- A plain h at the end of a word does not count after a vowel: Torah is
  Tora. A final ch does: Tanakh is not Tana.
- After a vowel, y is i: Leyb is Leib.
- A final -sky, -ski or -skii is one ending.

In Hebrew letters a doubled vav or yod is single: ספרייה is ספריה.

Everything else that differs between two spellings, such as a vowel, or
the s and t of Shabbos and Shabbat, has no rule that does not also join
different words. Those are listed instead, in `catalog.spellings`.
"""

import re
import unicodedata
from functools import lru_cache

from catalog import letters

MIN_LETTERS = 4
MIN_KEY = 3

# Goes in front of a word that has no key, where the place of every word
# in a text has to be kept. No key begins with it.
NO_KEY = "0"

# ḥ as romanizations write it, with a dot, a line or a curve below.
_HET_RE = re.compile("[hH][\u0323\u0331\u032e]")

_LATIN_RE = re.compile("[a-z]+")
_HEBREW_RE = re.compile("[\u05d0-\u05ea]+")

# Longest first. All are replaced in one pass, so that the "th" in
# "tkhines", once its kh is h, is not read as one sound. Letters that no
# key has otherwise stand for sh (q) and ts (w).
_SOUNDS = {
    "tsch": "q",
    "tch": "q",
    "sch": "q",
    "sh": "q",
    "tz": "w",
    "ts": "w",
    "z": "w",
    "kh": "h",
    "ch": "h",
    "ph": "f",
    "th": "t",
    "ck": "k",
    "q": "k",
    "w": "v",
    "j": "y",
}
_SOUNDS_RE = re.compile("|".join(_SOUNDS))
_HARD_C_RE = re.compile("c(?![eihkz])")
_FINAL_H_RE = re.compile("(?<=[aeiou])h$")
_DOUBLED_RE = re.compile(r"(.)\1+")
_Y_AFTER_VOWEL_RE = re.compile("(?<=[aeiou])y")
_Y_BEFORE_I_RE = re.compile("^y(?=i)")
_SKY_RE = re.compile("(?<=[sw])k[iy]+$")
_DOUBLED_VAV_YOD_RE = re.compile(r"([\u05d5\u05d9])\1+")
_VOWELS = "aeiouy"
_NO_VOWELS = str.maketrans("", "", _VOWELS)
_LOOSELY_ALIKE = str.maketrans("tb", "sv")
_VAV_YOD_RE = re.compile("[\u05d5\u05d9]")


@lru_cache(maxsize=2**16)
def key(word):
    """The key for *word*, a word as `words` gives it, or ``""`` when it
    is too short to have one or is in letters the rule does not cover."""
    if _HEBREW_RE.fullmatch(word):
        single = _DOUBLED_VAV_YOD_RE.sub(r"\1", word)
        return single if len(single) >= MIN_KEY else ""
    if len(word) < MIN_LETTERS or not _LATIN_RE.fullmatch(word):
        return ""
    word = _FINAL_H_RE.sub("", word)
    word = _HARD_C_RE.sub("k", word)
    word = _SOUNDS_RE.sub(lambda found: _SOUNDS[found[0]], word)
    word = _DOUBLED_RE.sub(r"\1", word)
    word = _Y_AFTER_VOWEL_RE.sub("i", word)
    word = _Y_BEFORE_I_RE.sub("", word)
    word = _DOUBLED_RE.sub(r"\1", word)
    word = _SKY_RE.sub("ki", word)
    return word if len(word) >= MIN_KEY else ""


def outline(key):
    """What is left of *key* without its vowels, with s read as t and b
    as v; in Hebrew letters, without any vav or yod inside it.

    Too loose to say that two words are one: Sofer and Sefer have the
    same outline. It is for offering a word, and not for matching it.
    """
    first, rest = key[0], key[1:]
    if _HEBREW_RE.fullmatch(key):
        return first + _VAV_YOD_RE.sub("", rest[:-1]) + rest[-1]
    if first in _VOWELS:
        first = "a"
    return (first + rest.translate(_NO_VOWELS)).translate(_LOOSELY_ALIKE)


def het_as_kh(text):
    """*text* with ḥ written kh, which is how it sounds.

    `catalog.letters` drops the dot and leaves an h, and then the end of
    Pesaḥ reads as a silent h, and the "sḥ" of Yitsḥaḳ as a sh. Written
    ch it would read as the "tsch" of Deutsch.
    """
    text = text or ""
    if text.isascii():
        return text
    return _HET_RE.sub("kh", unicodedata.normalize("NFD", text))


def _place(word):
    return key(word) or NO_KEY + word


def places(text):
    """What stands for each word of *text*, in order: its key, or the
    word itself, marked as having none."""
    return [_place(word) for word in letters.words(het_as_kh(text))]


def place(word):
    """What stands for *word*, as somebody writes it. Tied words count
    as one, as in be-Av, and ``""`` is for text that is not one word."""
    read = letters.closed_up(het_as_kh(word))
    return _place(read[0]) if len(read) == 1 else ""


def readings(text):
    """What stands for the words of *text*, for each way that
    `letters.spellings` reads it and that has a key in it."""
    found = {}
    for reading in letters.spellings(het_as_kh(text)):
        places = [_place(word) for word in reading.split()]
        if any(not place.startswith(NO_KEY) for place in places):
            found[" ".join(places)] = None
    return list(found)
