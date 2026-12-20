"""English names for the ISO 639 language codes stored on records.

The code is the interchange value and is what gets stored: it round-trips
against ``source_marc`` and stays correct when the name for a language
changes. The name is derived for display only.

MARC 008/35-37 carries ISO 639-2/**B** bibliographic codes, so a German
record says ``ger``, not ``deu``. pycountry indexes ISO 639-3, where the
bibliographic forms exist only as an alias on the 639-3 entry --
``languages.get(alpha_3="ger")`` is ``None`` and only
``languages.get(bibliographic="ger")`` finds German. Twenty languages
diverge that way, so an alpha_3 lookup on its own renders every one of
them blank. The two indexes are disjoint -- no bibliographic code is
also somebody's alpha_3 -- so both have to be consulted, in either
order.

A page marks its text with another form of the code, the BCP 47 tag an
HTML ``lang`` attribute takes: ``de`` for ``ger``, ``he`` for ``heb``,
and ``he-Latn`` for Hebrew in Latin letters. ``text_language`` gives it.
"""

import re
import unicodedata
from functools import cache

import pycountry

from catalog.marc_languages import MARC_LANGUAGES

# Language codes withdrawn from MARC, mapped to their replacements.
# Records catalogued before a withdrawal still carry the old code, and
# ISO 639-3 has since handed most of these codes to unrelated languages
# -- `gae` meant Scottish Gaelic in MARC and means Guarequena in 639-3 --
# so the redirect has to run before pycountry sees the code.
WITHDRAWN_CODES = {
    "cam": "khm",  # Khmer
    "esp": "epo",  # Esperanto
    "eth": "gez",  # Ethiopic
    "far": "fao",  # Faroese
    "fri": "fry",  # Frisian
    "gae": "gla",  # Scottish Gaelic
    "gag": "glg",  # Galician
    "gal": "orm",  # Oromo
    "gua": "grn",  # Guarani
    "int": "ina",  # Interlingua
    "iri": "gle",  # Irish
    "kus": "kos",  # Kusaie
    "lan": "oci",  # Occitan
    "lap": "smi",  # Sami
    "max": "glv",  # Manx
    "mla": "mlg",  # Malagasy
    "mol": "ron",  # Moldavian
    "sao": "smo",  # Samoan
    "scc": "srp",  # Serbian
    "scr": "hrv",  # Croatian
    "sho": "sna",  # Shona
    "snh": "sin",  # Sinhalese
    "sso": "sot",  # Sotho
    "swz": "ssw",  # Swazi
    "tag": "tgl",  # Tagalog
    "taj": "tgk",  # Tajik
    "tar": "tat",  # Tatar
    "tsw": "tsn",  # Tswana
}

# ISO 639-3 names that read as scholarly apparatus on a catalog page.
# Keyed by the alpha_3 the code resolves to, so both halves of a
# bibliographic/terminology pair get the same answer.
NAME_OVERRIDES = {
    "arc": "Aramaic",  # Official Aramaic (700-300 BCE)
    "ell": "Greek",  # Modern Greek (1453-)
}

# ISO 639-3 marks macrolanguages in the name; ISO 639-2 and MARC do not.
_MACROLANGUAGE = re.compile(r"\s*\(macrolanguage\)$")


# Codes for something other than one language: undetermined, no
# linguistic content, several, and uncoded.
_NOT_ONE_LANGUAGE = {"und", "zxx", "mul", "mis"}

# The languages not written in Latin letters, by the script of each, as
# the first word of its letters' Unicode names. In Latin letters one of
# these is romanized.
_SCRIPTS = {
    "HEBREW": ("heb", "yid", "arc", "jrb", "jpr", "lad"),
    "SYRIAC": ("arc", "syc", "syr"),
    "ARABIC": ("ara", "per", "ota", "urd", "pus"),
    "CYRILLIC": ("rus", "ukr", "bel", "bul", "mac", "srp", "chu"),
    "GREEK": ("gre", "grc"),
    "ARMENIAN": ("arm",),
    "GEORGIAN": ("geo",),
    "ETHIOPIC": ("amh", "gez", "tir"),
    "CJK": ("chi", "jpn", "kor"),
    "HIRAGANA": ("jpn",),
    "KATAKANA": ("jpn",),
    "HANGUL": ("kor",),
    "DEVANAGARI": ("hin", "san", "mar"),
    "THAI": ("tha",),
}
_NOT_LATIN = {code for codes in _SCRIPTS.values() for code in codes}

# What a script is read as when nothing says which language it is, as
# for the name of an author or a Hebrew title on an English record.
_USUAL_LANGUAGE = {
    "HEBREW": "he",
    "ARABIC": "ar",
    "CYRILLIC": "ru",
    "GREEK": "el",
}


def _key(code):
    key = str(code or "").strip().lower()
    return WITHDRAWN_CODES.get(key, key)


def _language(key):
    return pycountry.languages.get(
        bibliographic=key
    ) or pycountry.languages.get(alpha_3=key)


@cache
def language_tag(code):
    """The BCP 47 tag for the language *code* identifies: ISO 639-1's
    two letters where the language has them, and otherwise ISO 639-3's
    three. ``""`` for a code that names no single language."""
    key = _key(code)
    language = None if key in _NOT_ONE_LANGUAGE else _language(key)
    if language is None:
        return ""
    return getattr(language, "alpha_2", "") or language.alpha_3


def _script(text):
    """The script of the first letter in *text* that belongs to one."""
    for char in str(text or ""):
        name = unicodedata.name(char, "").partition(" ")[0]
        if name == "LATIN" or name in _SCRIPTS:
            return name
    return ""


def text_language(text, code=""):
    """The tag for *text* from a record in the language *code*, or
    ``""`` when nothing says what language it is in.

    The record's language holds for text in a script that language is
    written in, and for Latin letters, which romanize a language that
    has another script. Text in any other script is in the language
    that script is usually read as.
    """
    script = _script(text)
    if script == "LATIN":
        tag = language_tag(code)
        return f"{tag}-Latn" if tag and _key(code) in _NOT_LATIN else tag
    if _key(code) in _SCRIPTS.get(script, ()):
        return language_tag(code)
    return _USUAL_LANGUAGE.get(script, "")


def language_name(code):
    """Return the English name of the language *code* identifies.

    Accepts ISO 639-2/B, ISO 639-2/T, ISO 639-3 and the ISO 639-5
    collective codes, in any case and with surrounding whitespace. A code
    with no match comes back trimmed but otherwise unchanged, so an
    unrecognized value still tells a cataloger what the record holds.
    """
    key = _key(code)
    if not key:
        return ""

    language = _language(key)
    if language is not None:
        return NAME_OVERRIDES.get(
            language.alpha_3, _MACROLANGUAGE.sub("", language.name)
        )

    family = pycountry.language_families.get(alpha_3=key)
    if family is not None:
        return family.name

    return MARC_LANGUAGES.get(key, str(code).strip())
