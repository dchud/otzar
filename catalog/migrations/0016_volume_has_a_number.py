"""Take the place in a set away from a record that has no volume number.

A place is a number. An empty one could be held by a single record per
set, so the rest of an unnumbered set had no place and the first did.
All of them are members of the set, which is what is known of them.
"""

from django.db import migrations, models
from django.db.models.functions import Cast, NullIf


def drop_places_without_a_number(apps, schema_editor):
    SeriesVolume = apps.get_model("catalog", "SeriesVolume")
    membership = apps.get_model("catalog", "Record").series.through
    places = SeriesVolume.objects.filter(volume_number="")
    membership.objects.bulk_create(
        [
            membership(record_id=record_id, series_id=series_id)
            for record_id, series_id in places.filter(
                record__isnull=False
            ).values_list("record_id", "series_id")
        ],
        ignore_conflicts=True,
    )
    places.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0015_description_and_roles"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="seriesvolume",
            options={
                "ordering": [
                    models.OrderBy(
                        NullIf(
                            Cast("volume_number", models.IntegerField()),
                            models.Value(0),
                        ),
                        nulls_last=True,
                    ),
                    "volume_number",
                ]
            },
        ),
        migrations.RunPython(
            drop_places_without_a_number, migrations.RunPython.noop
        ),
        migrations.AddConstraint(
            model_name="seriesvolume",
            constraint=models.CheckConstraint(
                condition=models.Q(("volume_number", ""), _negated=True),
                name="seriesvolume_has_a_number",
            ),
        ),
    ]
