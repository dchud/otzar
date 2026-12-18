"""Read each imported record's title statement by script.

The import used to take the title from 245 and file the linked 880, or a
Hebrew 245 over again, as the romanized title. That gave a romanized 245
as the title and the form on the item as its romanization, and repeated
a Hebrew title that has no romanization. A record whose title statement
is still what that reading gave is read again: the title, its part and
the statement of responsibility from the field in the item's own script,
or from the other where only that one has it, and the romanized title
from the one in Latin letters. A record a cataloger has changed since is
left as it is.

The search index holds both titles. Rebuild it afterwards with
``manage.py reindex``.
"""

import re
import unicodedata

from django.db import migrations
from django.utils.text import slugify

LATIN_LETTER_NAMES = (
    "LATIN ",
    "FULLWIDTH LATIN ",
    "MODIFIER LETTER ",
    "FEMININE ORDINAL ",
    "MASCULINE ORDINAL ",
)
HEBREW = re.compile(r"[\u0590-\u05FF]")
PARTS = {
    "volume_part_number": "n",
    "volume_part_title": "p",
    "statement_of_responsibility": "c",
}


def data_fields(marc, tag):
    for entry in marc.get("fields", []):
        if isinstance(entry, dict) and isinstance(entry.get(tag), dict):
            yield entry[tag]


def text(field, codes):
    """The field's values for each of *codes* in turn, joined."""
    from sources.marc import strip_control_characters

    return " ".join(
        strip_control_characters(value)
        for wanted in codes
        for subfield in field.get("subfields", [])
        for code, value in subfield.items()
        if code == wanted and isinstance(value, str)
    )


def clean(value):
    from catalog.utils import strip_marc_punctuation

    return unicodedata.normalize("NFC", strip_marc_punctuation(value))


def non_latin_letters(value):
    return sum(
        char.isalpha()
        and not unicodedata.name(char, "").startswith(LATIN_LETTER_NAMES)
        for char in value
    )


def linked_880(marc):
    for field in data_fields(marc, "880"):
        if text(field, "6").startswith("245-") and text(field, "ab"):
            return field
    return None


def title_fields(marc, main):
    """The fields holding the title statement, the one transcribing the
    title first, and the romanized title."""
    main_title = text(main, "ab")
    linked = linked_880(marc)
    if linked is not None:
        linked_title = text(linked, "ab")
        difference = non_latin_letters(linked_title) - non_latin_letters(
            main_title
        )
        if difference > 0:
            return [linked, main], main_title
        if difference < 0:
            return [main, linked], linked_title
        return [main, linked], ""
    if non_latin_letters(main_title):
        for variant in data_fields(marc, "246"):
            title = text(variant, "ab")
            if (
                title
                and "translit" in text(variant, "i").lower()
                and not non_latin_letters(title)
            ):
                return [main], title
    return [main], ""


def old_reading(marc, main):
    title = text(main, "ab")
    linked = linked_880(marc)
    if linked is not None:
        romanized = text(linked, "ab")
    else:
        romanized = title if HEBREW.search(title) else ""
    return {
        "title": clean(title),
        "title_romanized": clean(romanized),
        **{name: clean(text(main, code)) for name, code in PARTS.items()},
    }


def new_reading(marc, main):
    fields, romanized = title_fields(marc, main)

    def part(codes):
        return next(filter(None, (text(f, codes) for f in fields)), "")

    return {
        "title": clean(part("ab")),
        "title_romanized": clean(romanized),
        **{name: clean(part(code)) for name, code in PARTS.items()},
    }


def slug_for(values):
    source = values["title_romanized"] or values["title"]
    return slugify(source, allow_unicode=True)[:255]


def read_titles_by_script(apps, schema_editor):
    Record = apps.get_model("catalog", "Record")
    changed = []
    for record in Record.objects.exclude(source_marc__isnull=True).iterator():
        marc = record.source_marc
        if not isinstance(marc, dict):
            continue
        main = next(data_fields(marc, "245"), None)
        if main is None:
            continue
        stored = {
            name: getattr(record, name)
            for name in ("title", "title_romanized", *PARTS)
        }
        # Cleaned again on both sides: a title imported before the
        # cleaning knew about directional marks still carries its slash.
        old = old_reading(marc, main)
        if any(clean(stored[name]) != clean(old[name]) for name in stored):
            continue
        new = new_reading(marc, main)
        if stored == new:
            continue
        # The slug follows the titles unless it was set by hand.
        if record.slug == slug_for(stored):
            record.slug = slug_for(new)
        for name, value in new.items():
            setattr(record, name, value)
        changed.append(record)

    Record.objects.bulk_update(
        changed,
        ["title", "title_romanized", "slug", *PARTS],
        batch_size=500,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0013_record_date_precision"),
    ]

    operations = [
        migrations.RunPython(read_titles_by_script, migrations.RunPython.noop),
    ]
