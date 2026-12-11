"""The design system, read from the stylesheet.

docs/design-system.md describes the roles; these tests hold the values in
assets/input.css, and the classes the templates use, to what it says.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings

from ingest.forms import RecordForm

ROOT = Path(settings.BASE_DIR)
STYLESHEET = (ROOT / "assets/input.css").read_text()
DOC = (ROOT / "docs/design-system.md").read_text()


def _section(pattern):
    match = re.search(pattern, STYLESHEET, re.DOTALL | re.MULTILINE)
    assert match, pattern
    return match.group(1)


THEME = _section(r"^@theme static \{\n(.*?)^\}")
DARK_BLOCK = _section(r"^  \.dark \{\n(.*?)^  \}")
COLOR = re.compile(r"--color-([a-z-]+):\s*(#[0-9a-f]{6});")
LIGHT = dict(COLOR.findall(THEME))
DARK = dict(COLOR.findall(DARK_BLOCK))
MODES = {"light": LIGHT, "dark": DARK}


def _luminance(hex_colour):
    channels = (int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in channels
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


TEXT = ["ink", "muted", "link", "danger", "warning", "success"]
GROUNDS = ["surface", "canvas", "subtle", "hover", "selected"]
STATES = ["danger", "warning", "success"]


def test_the_stylesheet_defines_the_roles():
    assert len(LIGHT) > 20


def test_every_role_has_a_dark_value():
    assert set(DARK) == set(LIGHT)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("ground", GROUNDS)
@pytest.mark.parametrize("text", TEXT)
def test_text_reads_on_every_background(mode, text, ground):
    colours = MODES[mode]
    assert contrast(colours[text], colours[ground]) >= 4.5


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("fill", ["accent", "accent-strong"])
def test_text_reads_on_the_accent(mode, fill):
    colours = MODES[mode]
    assert contrast(colours["on-accent"], colours[fill]) >= 4.5


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("state", STATES)
def test_a_state_reads_on_its_own_background(mode, state):
    colours = MODES[mode]
    assert contrast(colours[state], colours[f"{state}-soft"]) >= 4.5


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("ground", ["surface", "canvas", "subtle"])
@pytest.mark.parametrize("edge", ["control", "accent"])
def test_field_edges_and_focus_can_be_seen(mode, edge, ground):
    # WCAG asks 3:1 of the boundary of a control and of a focus
    # indicator against what surrounds it.
    colours = MODES[mode]
    assert contrast(colours[edge], colours[ground]) >= 3


@pytest.mark.parametrize("role", sorted(LIGHT))
def test_every_role_is_described_on_the_docs_page(role):
    state, _, part = role.rpartition("-")
    if part in ("soft", "line") and state in STATES:
        assert f"`{state}`" in DOC and f"`-{part}`" in DOC
    else:
        assert f"`{role}`" in DOC


SIZES = dict(re.findall(r"--text-(\w+):\s*([\d.]+)rem;", THEME))
LEADING = dict(re.findall(r"--text-(\w+)--line-height:\s*([\d.]+)rem;", THEME))


@pytest.mark.parametrize("size", sorted(SIZES))
def test_the_docs_page_gives_each_size_as_the_stylesheet_does(size):
    px = round(float(SIZES[size]) * 16)
    line = round(float(LEADING[size]) * 16)
    row = re.search(rf"^\| `text-{size}` +\| ([^|]+)\|", DOC, re.MULTILINE)
    assert row, size
    assert row.group(1).strip() == f"{px} / {line} px"


# Classes outside the system produce no style, so a template that uses
# one fails silently. Every colour class has to name a role, and the
# other cleared groups have to use the system's own names.
ROLES = set(LIGHT) | {"transparent", "current", "inherit"}
NOT_A_COLOUR = {
    "text": {
        *SIZES,
        *["left", "right", "center", "justify", "start", "end"],
        *["wrap", "nowrap", "balance", "pretty", "ellipsis", "clip"],
    },
    "border": {
        *[
            "solid",
            "dashed",
            "dotted",
            "double",
            "none",
            "hidden",
            "collapse",
            "separate",
        ],
    },
    "divide": {"x", "y", "solid", "dashed", "dotted", "none"},
    "outline": {"none", "hidden", "solid", "dashed", "dotted", "double"},
    "ring": {"inset"},
    "bg": {"none", "cover", "contain", "center", "no-repeat", "fixed"},
    "fill": {"none"},
    "stroke": {"none"},
}
WIDTH = re.compile(r"^(?:[xytbserl]-?)?\d*$|^offset-\d+$")
COLOUR_CLASS = re.compile(
    r"^(text|bg|border|divide|outline|ring|fill|stroke|placeholder)"
    r"(?:-(.*?))?(?:/\d+)?$"
)
ROUNDED = re.compile(
    r"^rounded(?:-[tbserlxy]{1,2})?-(control|panel|full|none)$"
)
SHADOW = re.compile(r"^shadow-(overlay|none)$")
WEIGHTS = {"normal", "medium", "semibold"}


def unknown(token):
    """Why *token* falls outside the system, or None if it is in it."""
    name = token.rsplit(":", 1)[-1].lstrip("!-")
    if "[" in name:
        return None
    if name.startswith("rounded"):
        return None if ROUNDED.match(name) else "radius"
    if name.startswith("shadow"):
        return None if SHADOW.match(name) else "shadow"
    weight = re.match(r"^font-(\w+)$", name)
    if weight and weight.group(1) not in WEIGHTS | {"sans", "mono"}:
        return "weight"
    colour = COLOUR_CLASS.match(name)
    if not colour:
        return None
    prop, value = colour.group(1), colour.group(2) or ""
    if value in ROLES or value in NOT_A_COLOUR.get(prop, ()):
        return None
    if prop in ("border", "divide", "outline", "ring") and WIDTH.match(value):
        return None
    return "colour" if prop != "text" else "colour or size"


def class_lists():
    """Every list of classes the application can put on a page."""
    files = sorted(
        path
        for folder in ("templates", "catalog/templates", "ingest/templates")
        for path in (ROOT / folder).glob("**/*.html")
    )
    for path in [*files, ROOT / "ingest/views.py"]:
        text = path.read_text()
        for match in re.finditer(r'(?<![\w:-])class="([^"]*)"', text):
            yield path.name, match.group(1)
        for match in re.finditer(r':class="([^"]*)"', text):
            for key in re.findall(r"'([^']*)'", match.group(1)):
                yield path.name, key
    for path in sorted((ROOT / "static/js").glob("*.js")):
        calls = r"classList\.(?:add|remove|toggle)\(\s*\"([^\"]+)\""
        for match in re.finditer(calls, path.read_text()):
            yield path.name, match.group(1)
    yield (
        "RecordForm",
        " ".join(re.findall(r'class="([^"]*)"', str(RecordForm()))),
    )


def test_templates_use_only_the_system():
    outside = sorted(
        {
            f"{where}: {token} ({reason})"
            for where, classes in class_lists()
            for token in classes.split()
            if re.fullmatch(r"[\w:/.!\[\]#-]+", token)
            and (reason := unknown(token))
        }
    )
    assert outside == []


@pytest.mark.parametrize(
    "token, reason",
    [
        ("text-gray-500", "colour or size"),
        ("dark:bg-gray-900", "colour"),
        ("hover:bg-blue-700", "colour"),
        ("text-3xl", "colour or size"),
        ("text-mutd", "colour or size"),
        ("rounded", "radius"),
        ("rounded-lg", "radius"),
        ("shadow-md", "shadow"),
        ("font-bold", "weight"),
    ],
)
def test_classes_outside_the_system_are_caught(token, reason):
    assert unknown(token) == reason


@pytest.mark.parametrize(
    "token",
    [
        "text-muted",
        "hover:bg-accent-strong",
        "border-b-2",
        "border-dashed",
        "text-sm",
        "sm:text-center",
        "rounded-panel",
        "bg-[#000]",
        "font-semibold",
        "divide-y",
    ],
)
def test_classes_inside_the_system_pass(token):
    assert unknown(token) is None
