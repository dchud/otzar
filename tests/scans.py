"""Scans for tests, and the address that confirms what one found."""

from django.urls import reverse

from ingest.candidates import candidate_key
from ingest.models import ScanResult


def scan_with(*candidates, **fields):
    """A pending scan that found *candidates*."""
    return ScanResult.objects.create(
        **{"scan_type": "isbn", "status": "pending", **fields},
        candidate_records=list(candidates),
    )


def confirm_url(scan, index=0):
    """Where to look over one of *scan*'s candidates and to add it."""
    key = candidate_key(scan.candidate_records[index])
    return reverse("confirm_candidate", args=[scan.pk, key])
