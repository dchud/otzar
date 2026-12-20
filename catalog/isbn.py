"""ISBNs in the form the catalog stores them, and in both lengths.

A book printed before 2007 carries a 10-digit ISBN and its barcode a
13-digit one. They are the same number: 978, the first nine digits, and
a check digit worked out again.
"""

import re

_DIGITS = re.compile(r"\d{9}[\dX]|\d{13}")


def compact(text):
    """*text* as an ISBN is stored, without hyphens or spaces, or ""
    where it does not have the shape of one."""
    digits = re.sub(r"[\s\-\u2010-\u2015]", "", str(text or "")).upper()
    return digits if _DIGITS.fullmatch(digits) else ""


def _check_digit_10(nine):
    total = sum(int(d) * w for d, w in zip(nine, range(10, 1, -1)))
    return "0123456789X"[-total % 11]


def _check_digit_13(twelve):
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(twelve))
    return str(-total % 10)


def has_check_digit(isbn):
    """Whether the last digit of a compact *isbn* is the one the rest
    make, which a digit mistyped or two swapped would spoil.

    Other goods carry 13-digit barcodes too; a book's starts with 978 or
    979.
    """
    if len(isbn) == 10:
        return isbn[-1] == _check_digit_10(isbn[:9])
    return isbn.startswith(("978", "979")) and (
        isbn[-1] == _check_digit_13(isbn[:12])
    )


def both_forms(text):
    """The 10- and 13-digit forms of one ISBN, the given one first.

    Only a 978 number has a 10-digit form. Empty when *text* is not an
    ISBN.
    """
    isbn = compact(text)
    if not isbn:
        return []
    if len(isbn) == 10:
        twelve = "978" + isbn[:9]
        return [isbn, twelve + _check_digit_13(twelve)]
    if isbn.startswith("978"):
        nine = isbn[3:12]
        return [isbn, nine + _check_digit_10(nine)]
    return [isbn]
