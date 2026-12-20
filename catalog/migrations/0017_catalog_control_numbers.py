"""Keep the number NLI and DNB file a record under, as LC's is kept.

It is what says a book is already here when it was printed before ISBNs.
"""

from django.db import migrations, models

TYPES = ("NLI", "DNB")


def _control_number(source_marc):
    for entry in (source_marc or {}).get("fields", []):
        if isinstance(entry.get("001"), str):
            return entry["001"].strip()
    return ""


def read_from_marc(apps, schema_editor):
    Record = apps.get_model("catalog", "Record")
    ExternalIdentifier = apps.get_model("catalog", "ExternalIdentifier")
    records = Record.objects.filter(source_catalog__in=TYPES).only(
        "pk", "source_catalog", "source_marc"
    )
    ExternalIdentifier.objects.bulk_create(
        [
            ExternalIdentifier(
                record_id=record.pk,
                identifier_type=record.source_catalog,
                value=number,
            )
            for record in records.iterator(chunk_size=500)
            if (number := _control_number(record.source_marc))
        ],
        batch_size=500,
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0016_volume_has_a_number")]

    operations = [
        migrations.AlterField(
            model_name="externalidentifier",
            name="identifier_type",
            field=models.CharField(
                choices=[
                    ("ISBN", "ISBN"),
                    ("LCCN", "LCCN"),
                    ("LCC", "LC Classification"),
                    ("DDC", "Dewey Decimal"),
                    ("NLI", "NLI Control Number"),
                    ("VIAF", "VIAF ID"),
                    ("OCLC", "OCLC Number"),
                    ("DNB", "DNB Control Number"),
                ],
                max_length=10,
            ),
        ),
        migrations.RunPython(read_from_marc, migrations.RunPython.noop),
    ]
