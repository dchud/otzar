"""OCLC numbers as WorldCat writes them, in what is stored already.

A catalog's 035 can carry the number with the prefixes OCLC's own
records use, (OCoLC)ocm00012345 or on1291697920, and another catalog's
record for the same book carries it bare. Read before the prefixes were
dropped, one book had two OCLC numbers.
"""

import importlib

import pytest
from django.apps import apps

from catalog.models import ExternalIdentifier, OtherSource, Record
from ingest.candidates import already_here
from ingest.models import ScanResult
from sources.marc import parse_record
from tests.candidates import marc_record

_catalog = importlib.import_module("catalog.migrations.0025_bare_oclc_numbers")
_ingest = importlib.import_module("ingest.migrations.0010_bare_oclc_numbers")


def _numbers(record):
    return sorted(
        record.external_identifiers.values_list("identifier_type", "value")
    )


@pytest.mark.django_db
class TestStoredNumbers:
    def test_a_prefixed_number_is_made_bare(self):
        record = Record.objects.create(title="Sefer")
        for value in ("(OCoLC)ocm00012345", "on1291697920"):
            record.external_identifiers.create(
                identifier_type="OCLC", value=value
            )
        record.external_identifiers.create(
            identifier_type="LCCN", value="on1291697920"
        )

        _catalog.bare_numbers(apps, None)

        assert _numbers(record) == [
            ("LCCN", "on1291697920"),
            ("OCLC", "12345"),
            ("OCLC", "1291697920"),
        ]

    def test_two_forms_of_one_number_on_a_record_become_one(self):
        record = Record.objects.create(title="Sefer")
        for value in ("1291697920", "(OCoLC)on1291697920", "on1291697920"):
            record.external_identifiers.create(
                identifier_type="OCLC", value=value
            )
        other = Record.objects.create(title="Sefer")
        other.external_identifiers.create(
            identifier_type="OCLC", value="on1291697920"
        )

        _catalog.bare_numbers(apps, None)
        _catalog.bare_numbers(apps, None)

        assert _numbers(record) == [("OCLC", "1291697920")]
        assert _numbers(other) == [("OCLC", "1291697920")]

    def test_a_value_that_is_no_number_is_left_alone(self):
        record = Record.objects.create(title="Sefer")
        record.external_identifiers.create(
            identifier_type="OCLC", value="unknown"
        )

        _catalog.bare_numbers(apps, None)

        assert _numbers(record) == [("OCLC", "unknown")]

    def test_what_another_catalog_gave_is_credited_still(self):
        record = Record.objects.create(title="Sefer")
        record.external_identifiers.create(
            identifier_type="OCLC", value="ocn123456789"
        )
        source = OtherSource.objects.create(
            record=record,
            catalog="LC",
            gave={"OCLC": ["ocn123456789"], "LCCN": ["on123"]},
        )

        _catalog.bare_numbers(apps, None)

        source.refresh_from_db()
        assert source.gave == {"OCLC": ["123456789"], "LCCN": ["on123"]}
        assert _numbers(record) == [("OCLC", "123456789")]

    def test_a_scan_waiting_offers_the_bare_number(self):
        scan = ScanResult.objects.create(
            scan_type="isbn",
            candidate_records=[
                {"title": "Sefer", "oclc": "(OCoLC)on1291697920"},
                {"title": "Sefer", "oclc": None},
                {"title": "Sefer"},
            ],
        )

        _ingest.bare_numbers(apps, None)

        scan.refresh_from_db()
        assert scan.candidate_records == [
            {"title": "Sefer", "oclc": "1291697920"},
            {"title": "Sefer", "oclc": None},
            {"title": "Sefer"},
        ]


@pytest.mark.django_db
def test_a_book_here_under_the_bare_number_is_found_from_a_prefixed_one():
    record = Record.objects.create(title="Sefer")
    ExternalIdentifier.objects.create(
        record=record, identifier_type="OCLC", value="1291697920"
    )
    candidate = parse_record(
        marc_record(("245", "$aSefer"), ("035", "$a(OCoLC)on1291697920"))
    )

    assert already_here([candidate]) == [[record]]
