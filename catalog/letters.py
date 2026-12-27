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
from bisect import bisect_right
from itertools import accumulate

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


class _ByCharacter(dict):
    """What each character is read as on its own, worked out when first
    met. One can be read as more than one word: ½ is 1, a space and 2."""

    def __missing__(self, code):
        read = _read(chr(code))
        self[code] = read
        return read


_BY_CHARACTER = _ByCharacter()

# In what a text is read as, a word begins with a letter and can have
# marks that do not count in front of it and in it. A run is words with
# a single tie between each and the next; a tie next to a space or
# another tie, or at either end of the text, joins nothing.
_WORD = "'*[^ '-][^ -]*"
_RUN_RE = re.compile(f"{_WORD}(?:-{_WORD})*")
# Around a word, these belong to the text it is in and not to the word.
_AROUND_WORDS = "\"'“”‟‘’‛`´[]"

_AFTER_APOSTROPHE_RE = re.compile(r"[a-z]'([a-z]{2,})")


def _read(text):
    # On its own this accent decomposes to a space and an accent.
    text = (text or "").replace("\u00b4", "'")
    folded = unicodedata.normalize("NFKD", text).casefold()
    return folded.translate(_READING)


def _reading(text):
    """*text* in NFC, and each run of tied words in what it is read as,
    as a match of `_RUN_RE`.

    `pieces` and `runs` both take their words from these, so that a
    word one of them has, the other has in the same place.
    """
    text = unicodedata.normalize("NFC", text or "")
    return text, list(_RUN_RE.finditer(text.translate(_BY_CHARACTER)))


def pieces(text):
    """The words of *text*, in a list for each run of tied ones."""
    _, found = _reading(text)
    return [run[0].replace("'", "").split("-") for run in found]


def words(text):
    """The words of *text*, those that are tied taken separately."""
    return [word for piece in pieces(text) for word in piece]


def closed_up(text):
    """The words of *text*, those that are tied taken as one."""
    return ["".join(piece) for piece in pieces(text)]


def runs(text):
    """The words of *text*, a run of tied words at a time: for each
    run, the run as written, and each word in it as read and as written.

    A word is written with the characters it is read from and the marks
    on either side of them, less any quotation marks, apostrophes or
    brackets at either end. A character read as two words, such as ½,
    is in each.
    """
    text, found = _reading(text)
    reads = list(map(_BY_CHARACTER.__getitem__, map(ord, text)))
    # Where each character's reading begins in the reading of the whole.
    starts = list(accumulate(map(len, reads), initial=0))

    def written(start, end):
        """The span in *text* of the characters read as what the whole
        is read as from *start* to *end*, with the marks next to them."""
        first = bisect_right(starts, start) - 1
        last = bisect_right(starts, end - 1)
        while first and not reads[first - 1].strip("'"):
            first -= 1
        while last < len(reads) and not reads[last].strip("'"):
            last += 1
        return first, last

    written_runs = []
    for run in found:
        start, words_in_run = run.start(), []
        for part in run[0].split("-"):
            span = written(start, start + len(part))
            words_in_run.append((part.replace("'", ""), span))
            start += len(part) + 1
        first, last = words_in_run[0][1][0], words_in_run[-1][1][1]
        written_runs.append(
            (
                text[first:last].strip(_AROUND_WORDS),
                [
                    (word, text[slice(*span)].strip(_AROUND_WORDS))
                    for word, span in words_in_run
                ],
            )
        )
    return written_runs


def as_written(text):
    """The words of *text* with their capitals, accents and marks, as
    `pieces` gives them without: for each run, the run and its words."""
    return [
        (run, [written for _, written in each]) for run, each in runs(text)
    ]


def spellings(text):
    """The ways *text* can be read, each as words with a space between:
    with tied words apart, then closed up where that is different.

    Either can find a name, but only the first says two names are the
    same: Bar-On is not Baron.
    """
    found = pieces(text)
    readings = (
        " ".join(word for piece in found for word in piece),
        " ".join("".join(piece) for piece in found),
    )
    return list(dict.fromkeys(filter(None, readings)))


def after_apostrophes(text):
    """What follows an apostrophe inside a word in Latin letters.

    In French and Italian it is the word itself, behind an article or a
    preposition: "Israël" in "d'Israël". Elsewhere it is the end of a
    word, which is worth finding less often and does no harm.
    """
    return _AFTER_APOSTROPHE_RE.findall(_read(text))
