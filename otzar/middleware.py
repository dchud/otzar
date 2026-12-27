import hmac

from django.conf import settings
from django.core.cache import caches
from django.http import HttpResponse, HttpResponseRedirect
from django.middleware.csp import get_nonce
from django.middleware.csrf import get_token
from django.utils.http import escape_leading_slashes

from otzar.client_ip import client_ip

# The session key that records a passed gate. The logout view carries
# it over to the session that replaces the one it ends.
SITE_PASSWORD_OK = "site_password_ok"

# How many wrong site passwords one address may enter, and how long it
# then waits. The count starts again that long after the last one.
MAX_WRONG_PASSWORDS = 10
WRONG_PASSWORD_WAIT = 60 * 60  # seconds

# The cache that holds the counts: one of settings.CACHES.
TRIES_CACHE = "gate"


class PermissionsPolicyMiddleware:
    """Let this site's own pages ask for the camera, which reads
    barcodes and photographs title pages, and let no page ask for the
    microphone, the location or a capture of the screen, none of which
    the site uses.

    Only Chromium-based browsers read the header; the others keep their
    own defaults.
    """

    POLICY = "camera=(self), microphone=(), geolocation=(), display-capture=()"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["Permissions-Policy"] = self.POLICY
        return response


class RobotsTagMiddleware:
    """Ask search engines not to index or follow any response.

    The catalog has no public audience. The header goes on every
    response, the site password gate page and the health check
    included, so a crawler that reaches any URL is told the same thing.
    It binds only crawlers that honour it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response


class SitePasswordMiddleware:
    """Optional site-wide password gate.

    When settings.SITE_PASSWORD is set, every page requires it,
    including the login pages: the gate's check is a constant-time
    comparison with no database write, so it stands in front of the
    password hash and the lockout bookkeeping that a login attempt
    costs. Authenticated users pass without it.

    Wrong passwords are counted for each address in the ``gate`` cache,
    which nothing else writes to, and past ``MAX_WRONG_PASSWORDS`` the
    address is refused without looking at what it sends. Guesses sent
    at the same moment can be counted as one, which lets a few more
    through and no more than that.

    Exempt paths are the health check, robots.txt, and the phone
    handoff URL, whose link signs the phone in by itself.
    """

    EXEMPT_PATHS = ("/health/", "/robots.txt", "/ingest/phone-auth/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        password = settings.SITE_PASSWORD
        if not password:
            return self.get_response(request)

        if request.user.is_authenticated:
            return self.get_response(request)

        if any(request.path.startswith(p) for p in self.EXEMPT_PATHS):
            return self.get_response(request)

        if request.session.get(SITE_PASSWORD_OK):
            return self.get_response(request)

        counts = caches[TRIES_CACHE]
        tries_key = f"site-password-tries:{client_ip(request)}"
        tries = counts.get(tries_key, 0)
        if tries >= MAX_WRONG_PASSWORDS:
            return self._page(
                request,
                "<p>Too many wrong passwords have been entered from this "
                "address. Try again in an hour.</p>\n",
                status=429,
            )

        guess = ""
        if request.method == "POST":
            guess = request.POST.get("site_password", "")
        if hmac.compare_digest(guess.encode(), password.encode()):
            counts.delete(tries_key)
            request.session[SITE_PASSWORD_OK] = True
            # The POST was meant for the gate, not for the view
            # underneath, so load that view afresh with a GET. A path
            # starting "//" would read as another host in Location.
            response = HttpResponseRedirect(
                escape_leading_slashes(request.get_full_path())
            )
            response.status_code = 303
            return response

        problem = ""
        if guess:
            counts.set(tries_key, tries + 1, WRONG_PASSWORD_WAIT)
            problem = '<p role="alert">That password is not right.</p>\n'
        return self._page(
            request,
            '<form method="post">\n'
            "<p>This site requires a password.</p>\n"
            f"{problem}"
            '<input type="hidden" name="csrfmiddlewaretoken" '
            f'value="{get_token(request)}">\n'
            '<input type="password" name="site_password" '
            'placeholder="Password" '
            'aria-label="Site password" required autofocus>\n'
            '<button type="submit">Enter</button>\n'
            "</form>\n",
        )

    def _page(self, request, body, status=200):
        # The page carries its style with it rather than linking the
        # stylesheet. The Content-Security-Policy admits an inline
        # <style> only with the response's nonce, which the CSP
        # middleware above this one adds to the header once it is used.
        nonce = get_nonce(request)
        nonce_attr = f' nonce="{nonce}"' if nonce is not None else ""
        return HttpResponse(
            "<!DOCTYPE html>\n"
            '<html lang="en">\n'
            '<head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width, initial-scale=1">\n'
            "<title>otzar</title>\n"
            f"<style{nonce_attr}>"
            "body{font-family:system-ui;display:flex;justify-content:center;"
            "align-items:center;min-height:100vh;margin:0;background:#f9fafb;"
            "color:#111827}"
            "form{text-align:center}"
            "input{padding:0.5rem;font-size:1rem;margin:0.5rem;"
            "background:#fff;color:#111827;border:1px solid #d1d5db;"
            "border-radius:0.25rem}"
            "button{padding:0.5rem 1rem;font-size:1rem;cursor:pointer;"
            "background:#2563eb;color:#fff;border:none;border-radius:0.25rem}"
            "@media(prefers-color-scheme:dark){"
            "body{background:#111827;color:#f9fafb}"
            "input{background:#1f2937;color:#f9fafb;border-color:#6b7280}"
            "button{background:#3b82f6;color:#fff}"
            "}</style>\n"
            f"</head>\n<body>\n{body}</body>\n</html>",
            status=status,
            content_type="text/html",
        )
