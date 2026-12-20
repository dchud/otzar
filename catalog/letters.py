"""What counts as a letter, wherever two pieces of text are compared.

One rule, used to search the catalog, to put its lists in order, and to
offer what it already has as a person types.

- Case, accents and vowel points do not count, and neither do marks
  inside a word: the signs a romanization uses for alef and ayin,
  apostrophes, quotation marks, geresh and gershayim, and brackets.
  "Yisrael" is "Yiśraʼel", and רמבם is רמב״ם.
- A hyphen or a full stop ties two words, which can also be read closed
  up: "ha-Leṿi" is "ha levi" and "halevi".
- Anything else separates words.
"""

import re
import unicodedata

# Letters that are not a plain letter with an accent.
_PLAIN = {
    "ł": "l",
    "ø": "o",
    "đ": "d",
    "ð": "d",
    "ı": "i",
    "æ": "ae",
    "œ": "oe",
    "þ": "th",
    # The Yiddish pairs, which are typed as one letter or as two.
    "װ": "וו",
    "ױ": "וי",
    "ײ": "יי",
}

# Marks inside a word that Unicode files as punctuation or symbols. The
# rest are marks and modifiers by category.
_INSIDE_WORDS = frozenset('‘‛`′"“”‟׳״[]')
# Kept as "'" while text is read, since what follows one can be a word.
_APOSTROPHES = frozenset("'’")
_TIES = frozenset("-\u2010\u2011\u05be.")


class _Reading(dict):
    """What each character is read as, worked out when first met."""

    def __missing__(self, code):
        character = chr(code)
        category = unicodedata.category(character)
        if character in _PLAIN:
            read = _PLAIN[character]
        elif character in _APOSTROPHES:
            read = "'"
        elif character in _TIES:
            read = "-"
        elif (
            category[0] == "M"
            or category in ("Lm", "Cf")
            or character in _INSIDE_WORDS
        ):
            read = ""
        elif category[0] in "LN":
            read = character
        else:
            read = " "
        self[code] = read
        return read


_READING = _Reading()

# A tie next to a space or another tie joins nothing.
_NO_TIE_RE = re.compile(r"[ -]{2,}|^-|-$")
_AFTER_APOSTROPHE_RE = re.compile(r"[a-z]'([a-z]{2,})")


def _read(text):
    # On its own this accent decomposes to a space and an accent.
    text = (text or "").replace("\u00b4", "'")
    folded = unicodedata.normalize("NFKD", text).casefold()
    return folded.translate(_READING)


def _tied(text):
    return _NO_TIE_RE.sub(" ", _read(text).replace("'", ""))


def words(text):
    """The words of *text*, those that are tied taken separately."""
    return _tied(text).replace("-", " ").split()


def closed_up(text):
    """The words of *text*, those that are tied taken as one."""
    return _tied(text).replace("-", "").split()


def pieces(text):
    """The words of *text*, in a list for each run of tied ones."""
    return [piece.split("-") for piece in _tied(text).split()]


def spellings(text):
    """The ways *text* can be read, each as words with a space between:
    with tied words apart, then closed up where that is different.

    Either can find a name, but only the first says two names are the
    same: Bar-On is not Baron.
    """
    readings = (" ".join(words(text)), " ".join(closed_up(text)))
    return list(dict.fromkeys(filter(None, readings)))


def after_apostrophes(text):
    """What follows an apostrophe inside a word in Latin letters.

    In French and Italian it is the word itself, behind an article or a
    preposition: "Israël" in "d'Israël". Elsewhere it is the end of a
    word, which is worth finding less often and does no harm.
    """
    return _AFTER_APOSTROPHE_RE.findall(_read(text))
