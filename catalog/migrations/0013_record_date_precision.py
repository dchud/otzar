"""Read each imported record's year from 008 Date 1.

The year used to be the first four digits found in 260/264 $c, which
misreads Hebrew-calendar years, short years and corrections, and the
printed date was kept only when no digits parsed. A record whose year
and printed date are still what that reading gave is read again: the
year and how much of it is known from Date 1, the printed date from
$c. A record a cataloger has changed since is left as it is.
"""

import re

from django.db import migrations, models

DATE_1 = re.compile(r"(\d{4})|(\d{3})u|(\d{2})uu")


def control_field(marc, tag):
    for entry in marc.get("fields", []):
        if isinstance(entry, dict) and isinstance(entry.get(tag), str):
            return entry[tag]
    return None


def printed_date(marc):
    """260 $c, or else 264 $c, from the first field with each tag, as
    the import reads it."""
    from sources.marc import strip_control_characters

    for tag in ("260", "264"):
        for entry in marc.get("fields", []):
            if isinstance(entry, dict) and isinstance(entry.get(tag), dict):
                values = [
                    strip_control_characters(value)
                    for subfield in entry[tag].get("subfields", [])
                    for code, value in subfield.items()
                    if code == "c"
                ]
                if values:
                    return " ".join(values)
                break
    return None


def coded_year(f008):
    if not f008 or len(f008) < 11:
        return None, "year"
    match = DATE_1.fullmatch(f008[7:11])
    if match is None:
        return None, "year"
    year, decade, century = match.groups()
    if year is not None:
        return int(year), "year"
    if decade is not None:
        return int(decade) * 10, "decade"
    return int(century) * 100, "century"


def read_years_from_008(apps, schema_editor):
    from catalog.utils import strip_marc_punctuation

    Record = apps.get_model("catalog", "Record")
    changed = []
    for record in Record.objects.exclude(source_marc__isnull=True).iterator():
        marc = record.source_marc
        if not isinstance(marc, dict):
            continue
        f008 = control_field(marc, "008")
        date = printed_date(marc)

        # What the import used to store.
        old_source = date
        if old_source is None and f008 and len(f008) >= 11:
            old_source = f008[7:11]
        digits = "".join(c for c in str(old_source or "") if c.isdigit())
        old_year = int(digits[:4]) if digits else None
        old_display = (
            strip_marc_punctuation(str(old_source))
            if old_source and not old_year
            else ""
        )
        if (
            record.date_of_publication != old_year
            or record.date_of_publication_display != old_display
        ):
            continue

        year, precision = coded_year(f008)
        record.date_of_publication = year
        record.date_of_publication_precision = precision
        record.date_of_publication_display = strip_marc_punctuation(date)
        changed.append(record)

    Record.objects.bulk_update(
        changed,
        [
            "date_of_publication",
            "date_of_publication_precision",
            "date_of_publication_display",
        ],
        batch_size=500,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0012_source_catalog_names"),
    ]

    operations = [
        migrations.AddField(
            model_name="record",
            name="date_of_publication_precision",
            field=models.CharField(
                choices=[
                    ("year", "Year"),
                    ("decade", "Decade"),
                    ("century", "Century"),
                ],
                default="year",
                help_text="How much of the year is known.",
                max_length=10,
            ),
        ),
        migrations.RunPython(read_years_from_008, migrations.RunPython.noop),
    ]
