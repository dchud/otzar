"""The order a list of headings is read in, and the letter each is under.

Headings file by their words, as ``catalog.letters`` reads them. Numbers
come first, in order of size, then headings in Latin letters, then
Hebrew, then other scripts.
"""

NUMBERS = "0–9"
OTHER = "Other"
LATIN = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
HEBREW = "אבגדהוזחטיכלמנסעפצקרשת"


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
