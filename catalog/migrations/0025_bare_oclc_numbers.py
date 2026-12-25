"""Keep each OCLC number as WorldCat writes it: the digits alone.

A catalog's 035 can give the number with the prefixes OCLC's own records
use, "(OCoLC)ocm00012345" or "on1291697920", and they were kept. Each is
made bare here, in a record's numbers and in what another catalog is
credited with giving. Where a record has the number in two forms, the
bare one is kept and the other removed.

The search index holds the numbers too. Rebuild it afterwards with
``manage.py reindex``, which the container runs at every start.
"""

import re

from django.db import migrations

# As sources.marc.oclc_number reads it.
PREFIXES = r"\(OCoLC\)\s*(?:oc[mn]|on)?|oc[mn]|on"
NUMBER = re.compile(rf"(?:(?:{PREFIXES})\s*)?0*(\d+)")


def bare(value):
    """*value* as WorldCat writes it, or as it is when it is no number."""
    number = NUMBER.fullmatch((value or "").strip())
    return number[1] if number else value


def bare_numbers(apps, schema_editor):
    ExternalIdentifier = apps.get_model("catalog", "ExternalIdentifier")
    OtherSource = apps.get_model("catalog", "OtherSource")

    oclc = ExternalIdentifier.objects.filter(identifier_type="OCLC")
    for identifier in oclc.order_by("pk"):
        value = bare(identifier.value)
        if value == identifier.value:
            continue
        if oclc.filter(record_id=identifier.record_id, value=value).exists():
            identifier.delete()
        else:
            identifier.value = value
            identifier.save(update_fields=["value"])

    for source in OtherSource.objects.filter(gave__has_key="OCLC"):
        numbers = list(dict.fromkeys(map(bare, source.gave["OCLC"])))
        if numbers != source.gave["OCLC"]:
            source.gave = {**source.gave, "OCLC": numbers}
            source.save(update_fields=["gave"])


class Migration(migrations.Migration):
    dependencies = [("catalog", "0024_catalogs_from_the_table")]

    operations = [
        migrations.RunPython(bare_numbers, migrations.RunPython.noop),
    ]
