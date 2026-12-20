"""The numbers NLI and DNB file a record under, read from stored MARC."""

import importlib

import pytest
from django.apps import apps

from catalog.models import ExternalIdentifier, Record

_migration = importlib.import_module(
    "catalog.migrations.0017_catalog_control_numbers"
)


def _record(catalog, *fields):
    return Record.objects.create(
        title="Sefer",
        source_catalog=catalog,
        source_marc={"leader": "", "fields": list(fields)},
    )


@pytest.mark.django_db
def test_each_catalogs_number_is_kept_under_its_own_name():
    nli = _record("NLI", {"001": " 990026819350205171 "})
    dnb = _record("DNB", {"001": "840117906"})
    _record("LC", {"001": "12345"})
    _record("NLI", {"008": "no number here"})
    Record.objects.create(title="Typed in by hand")

    # Run twice, as after a migration that stopped partway.
    _migration.read_from_marc(apps, None)
    _migration.read_from_marc(apps, None)

    assert set(
        ExternalIdentifier.objects.values_list(
            "record", "identifier_type", "value"
        )
    ) == {
        (nli.pk, "NLI", "990026819350205171"),
        (dnb.pk, "DNB", "840117906"),
    }
    assert ExternalIdentifier.objects.count() == 2
