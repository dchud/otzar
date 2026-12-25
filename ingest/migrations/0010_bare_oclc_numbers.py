"""Offer each OCLC number a scan found as WorldCat writes it.

A catalog's 035 can give the number with the prefixes OCLC's own records
use, "(OCoLC)ocm00012345" or "on1291697920", and the records a scan
found kept them. A record added from one of those would have the number
in a form no other catalog gives, so each is made bare here.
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
    ScanResult = apps.get_model("ingest", "ScanResult")
    for scan in ScanResult.objects.exclude(candidate_records=[]).iterator():
        changed = False
        for candidate in scan.candidate_records or []:
            if not isinstance(candidate, dict) or not candidate.get("oclc"):
                continue
            value = bare(candidate["oclc"])
            if value != candidate["oclc"]:
                candidate["oclc"] = value
                changed = True
        if changed:
            scan.save(update_fields=["candidate_records"])


class Migration(migrations.Migration):
    dependencies = [("ingest", "0009_scanresult_not_asked")]

    operations = [
        migrations.RunPython(bare_numbers, migrations.RunPython.noop),
    ]
