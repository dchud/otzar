"""Who may use the admin and delete records.

A staff account signed in with its password may. The same account signed
in on a phone by a QR code may not: that session has the rights of an
ordinary account, since whoever holds the phone never typed a password.
"""

from functools import wraps

from django.contrib.admin import AdminSite as DjangoAdminSite
from django.contrib.auth.views import redirect_to_login
from django.urls import reverse

# The session key that marks a session started by a QR code. The scan
# pages lay themselves out for a phone by it.
PHONE_SESSION = "phone_scanner"


def is_phone_session(request):
    return bool(request.session.get(PHONE_SESSION))


def is_staff_session(request):
    user = request.user
    return user.is_active and user.is_staff and not is_phone_session(request)


def staff_session_required(view):
    """Send anyone without a staff session to the admin's login page."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if is_staff_session(request):
            return view(request, *args, **kwargs)
        return redirect_to_login(
            request.get_full_path(), reverse("admin:login")
        )

    return wrapped


class AdminSite(DjangoAdminSite):
    def has_permission(self, request):
        return is_staff_session(request)
