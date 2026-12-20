"""A phone link for tests, made as the scan page makes one."""

from django.test import Client
from django.urls import reverse

from ingest.models import PhoneLink


def phone_link(user, target="isbn"):
    """A link shown by *user*, signed in on a computer."""
    computer = Client()
    computer.force_login(user)
    return PhoneLink.objects.create(
        user=user, target=target, session_key=computer.session.session_key
    )


def phone_path(user, target="isbn"):
    """The path a phone opens from the QR code."""
    link = phone_link(user, target)
    return reverse("phone_scan_auth", args=[link.token])
