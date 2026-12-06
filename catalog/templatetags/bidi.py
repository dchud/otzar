"""Text direction for catalog values.

Every catalog value is marked with its own direction, decided here from
its first strong character: the rule the Unicode bidirectional
algorithm applies to a paragraph, and the one a browser applies to
dir="auto". Deciding it on the server rather than leaving dir="auto" to
the browser keeps a value's direction independent of how the template
nests it: dir="auto" skips any child element that sets its own dir, so a
heading holding a marked span resolves left to right.

Two filters, for the two places a value sits:

``dir_attr`` writes the dir attribute for a block that holds one value
and nothing else, such as a title or a result's heading. The block then
aligns to the start of its own script, so a Hebrew title lines up on
the right as it wraps.

``bdi`` isolates a value inside other text: a name beside its dates, a
publisher beside its place, a value in a column of fields. The value
keeps its own direction and its punctuation, and the line around it
keeps its alignment.

Text that runs to several lines, such as a note, is left to dir="auto"
in the template instead: the stylesheet gives each of its lines its own
direction (unicode-bidi: plaintext), which no single value from here
could.
"""

import unicodedata

from django import template
from django.utils.html import format_html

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


@register.filter
def dir_attr(value):
    """The dir attribute for a block holding *value*, with its leading
    space: ``<h1{{ record.title|dir_attr }}>``. Nothing when the value
    has no strong character, so the block takes its direction from the
    one around it."""
    direction = text_direction(value)
    if not direction:
        return ""
    return format_html(' dir="{}"', direction)


@register.filter
def bdi(value):
    """*value* isolated in a ``<bdi>`` carrying its direction, or
    nothing for an empty or missing value."""
    if value is None or value == "":
        return ""
    direction = text_direction(value)
    if not direction:
        return format_html("<bdi>{}</bdi>", value)
    return format_html('<bdi dir="{}">{}</bdi>', direction, value)
