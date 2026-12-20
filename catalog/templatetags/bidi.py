"""Text direction and language for catalog values.

Every catalog value is marked with its own direction, decided here from
its first strong character: the rule the Unicode bidirectional
algorithm applies to a paragraph, and the one a browser applies to
dir="auto". Deciding it on the server rather than leaving dir="auto" to
the browser keeps a value's direction independent of how the template
nests it: dir="auto" skips any child element that sets its own dir, so a
heading holding a marked span resolves left to right.

It is marked with its language too, which a screen reader picks a voice
by. What is copied from the book, such as its title, its publisher and
its series, takes the record's language as an argument. A name or a
subject is the catalog's own and takes none: its script says what can be
told.

Two filters, for the two places a value sits:

``text_attrs`` writes the dir and lang attributes for a block that holds
one value and nothing else, such as a title or a result's heading. The
block then aligns to the start of its own script, so a Hebrew title
lines up on the right as it wraps. ``dir_attr`` writes the direction
alone, for a line of several values that starts as the first one does;
each value in it is marked by ``bdi``.

``bdi`` isolates a value inside other text: a name beside its dates, a
publisher beside its place, a value in a column of fields. The value
keeps its own direction and its punctuation, and the line around it
keeps its alignment.

Text that runs to several lines, such as a note, is left to dir="auto"
in the template instead: the stylesheet gives each of its lines its own
direction (unicode-bidi: plaintext), which no single value from here
could. ``lang_attr`` marks its language.
"""

import unicodedata

from django import template
from django.utils.html import format_html, format_html_join

from catalog.language_codes import text_language

register = template.Library()

_RIGHT_TO_LEFT = frozenset({"R", "AL"})


def text_direction(text):
    """``"rtl"`` or ``"ltr"`` from the first strong character of *text*,
    or ``""`` when it has none, as digits and punctuation do not."""
    for char in str(text or ""):
        kind = unicodedata.bidirectional(char)
        if kind == "L":
            return "ltr"
        if kind in _RIGHT_TO_LEFT:
            return "rtl"
    return ""


def _attrs(direction, language):
    """Both attributes, each with its leading space and each left out
    when it has no value."""
    attrs = (("dir", direction), ("lang", language))
    return format_html_join(
        "", ' {}="{}"', (attr for attr in attrs if attr[1])
    )


@register.filter
def text_attrs(value, code=""):
    """The dir and lang attributes for a block holding *value*, with
    their leading space: ``<h1{{ record.title|text_attrs:record.language
    }}>``. What cannot be told is left out, and the block takes it from
    the one around it."""
    return _attrs(text_direction(value), text_language(value, code))


@register.filter
def dir_attr(value):
    """The dir attribute alone, for a block of several values that
    starts on the side *value* does."""
    return _attrs(text_direction(value), "")


@register.filter
def lang_attr(value, code=""):
    """The lang attribute alone, for a block whose lines each have a
    direction of their own."""
    return _attrs("", text_language(value, code))


def _isolated(value, language):
    if value is None or value == "":
        return ""
    attrs = _attrs(text_direction(value), language)
    return format_html("<bdi{}>{}</bdi>", attrs, value)


@register.filter
def bdi(value, code=""):
    """*value* isolated in a ``<bdi>`` carrying its direction and its
    language, or nothing for an empty or missing value."""
    return _isolated(value, text_language(value, code))


@register.filter
def romanized_bdi(value, name):
    """*value*, the romanized form of *name*, as ``bdi`` writes it: in
    the language of the name."""
    original = text_language(name)
    romanized = f"{original}-Latn" if original else ""
    return _isolated(value, text_language(value) or romanized)
