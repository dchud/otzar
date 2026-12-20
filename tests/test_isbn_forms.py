"""An ISBN as it is stored, and in its other length."""

import pytest

from catalog.isbn import both_forms, compact


@pytest.mark.parametrize(
    "text,stored",
    [
        ("978-0-8276-0942-6", "9780827609426"),
        ("978 0827609426", "9780827609426"),
        ("0-8044-2957-x", "080442957X"),
        ("978\u20110\u20118276\u20110942\u20116", "9780827609426"),
        ("97808276094", ""),
        ("Talmud", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_compact(text, stored):
    assert compact(text) == stored


@pytest.mark.parametrize(
    "text,forms",
    [
        ("0827609426", ["0827609426", "9780827609426"]),
        ("9780827609426", ["9780827609426", "0827609426"]),
        ("9780804429573", ["9780804429573", "080442957X"]),
        ("9791090636071", ["9791090636071"]),
        ("not one", []),
    ],
)
def test_both_forms(text, forms):
    assert both_forms(text) == forms
