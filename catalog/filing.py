"""The order a list of headings is read in, and the letter each is under.

Headings file by their letters: case, accents, quotation marks and other
punctuation do not count, and neither do the signs a romanization uses
for alef and ayin. Numbers come first, in order of size, then headings
in Latin letters, then Hebrew, then other scripts.
"""

import unicodedata

NUMBERS = "0–9"
OTHER = "Other"
LATIN = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
HEBREW = "אבגדהוזחטיכלמנסעפצקרשת"

# Latin letters that are not a plain letter with an accent.
_LATIN_LETTERS = str.maketrans(
    {
        "ł": "l",
        "ø": "o",
        "đ": "d",
        "ð": "d",
        "ı": "i",
        "æ": "ae",
        "œ": "oe",
        "þ": "th",
    }
)


def words(text):
    """The words *text* files by. A hyphen or a slash separates two."""
    folded = unicodedata.normalize("NFKD", text).casefold()
    kept = []
    for character in folded.translate(_LATIN_LETTERS):
        category = unicodedata.category(character)
        if category in ("Zs", "Pd") or character in "/\u2044":
            kept.append(" ")
        elif category[0] in "LN" and category != "Lm":
            kept.append(character)
    return "".join(kept).split()


def letter(found):
    """The letter the words *found* are under, as an index lists it."""
    if not found:
        return OTHER
    first = found[0][0]
    if first.isnumeric():
        return NUMBERS
    if first.upper() in LATIN or first in HEBREW:
        return first.upper()
    return OTHER


def sort_key(found):
    """What puts the words *found* in their place among others."""
    under = letter(found)
    if under == NUMBERS:
        script = 0
    elif under in LATIN:
        script = 1
    elif under in HEBREW:
        script = 2
    else:
        script = 3
    return (
        script,
        not found,
        [
            (0, int(word), "") if word.isdecimal() else (1, 0, word)
            for word in found
        ],
    )
