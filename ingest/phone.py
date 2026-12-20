"""Signing a phone in from the scan pages on a computer.

The pages show a QR code holding a link. Opening it on a phone starts a
session as the person at the computer, with no password typed, so the
link and the session are both held to less than a login gives: see
``PhoneLink`` for the link, and ``otzar.staff`` for what the session may
not do.
"""

from datetime import timedelta

from django.contrib.auth import login
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from otzar.staff import PHONE_SESSION, is_phone_session

# How long a phone stays signed in, counted from the sign-in whatever it
# does meanwhile: a day's cataloging, and a phone left on a shelf is
# signed out by the next morning.
SESSION_LIFETIME = timedelta(hours=12)

# Which scan page the phone was sent to, for a link opened twice.
_TARGET = "phone_scan_target"

# The URL name of the scan page each kind of link opens.
TARGETS = {"isbn": "isbn_scan", "title": "title_page_scan"}


def sign_in(request, link):
    """Start the phone's session as the person whose link it opened."""
    # The link stands in for the password, so no backend authenticated
    # this user, and login() has to be told which one the session
    # belongs to: with django-axes installed there is more than one.
    login(
        request,
        link.user,
        backend="django.contrib.auth.backends.ModelBackend",
    )
    request.session[PHONE_SESSION] = True
    request.session[_TARGET] = link.target
    request.session.set_expiry(SESSION_LIFETIME)


def page_for(request):
    """The scan page a phone already signed in was sent to, or None."""
    if not (request.user.is_authenticated and is_phone_session(request)):
        return None
    return TARGETS.get(request.session.get(_TARGET), TARGETS["isbn"])


@receiver(user_logged_in)
def _password_login_is_a_full_session(sender, request, user, **kwargs):
    """Logging in with a password on a phone that a link had signed in
    lifts the link's limits. ``sign_in`` sets them after this runs."""
    if request.session.pop(PHONE_SESSION, None):
        request.session.pop(_TARGET, None)
        request.session.set_expiry(None)
