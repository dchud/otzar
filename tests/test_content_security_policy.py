"""The Content-Security-Policy and Permissions-Policy headers, the
image sources the policy allows for the media bucket, and the markup
the policy would refuse.

Whether each page works under the policy in a browser is
tests/e2e/test_content_security_policy.py.
"""

import pathlib
import re
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.core.checks import Tags, run_checks
from django.test import Client
from storages.backends.s3 import S3Storage

from otzar.settings import media_sources

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP = {".venv", "staticfiles", "node_modules", ".claude", "tmp", "site"}

POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-eval' 'wasm-unsafe-eval'; "
    "style-src 'self'; "
    "img-src 'self'{media}; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


def _nonce(response):
    """The nonce of the page's <style> element and the one its header
    allows."""
    body = re.search(r'<style nonce="([^"]+)"', response.content.decode())
    header = re.search(
        r"style-src [^;]*'nonce-([^']+)'",
        response.headers["Content-Security-Policy"],
    )
    return body and body[1], header and header[1]


@pytest.mark.django_db
class TestHeaders:
    def test_a_page_is_sent_the_policy(self, client):
        media = "".join(
            " " + source
            for source in media_sources(
                settings.AWS_S3_MEDIA_BUCKET,
                settings.AWS_S3_REGION,
                settings.AWS_S3_ENDPOINT_URL,
            )
        )
        response = client.get("/accounts/login/")
        assert response.headers["Content-Security-Policy"] == POLICY.format(
            media=media
        )
        assert "Content-Security-Policy-Report-Only" not in response.headers

    def test_a_page_is_sent_the_permissions_policy(self, client):
        response = client.get("/accounts/login/")
        assert response.headers["Permissions-Policy"] == (
            "camera=(self), microphone=(), geolocation=(), display-capture=()"
        )

    def test_the_gate_page_styles_itself_with_the_nonce(
        self, client, settings
    ):
        settings.SITE_PASSWORD = "open-sesame"
        response = client.get("/")
        body, header = _nonce(response)
        assert body is not None
        assert body == header

    def test_the_csrf_failure_page_styles_itself_with_the_nonce(self):
        response = Client(enforce_csrf_checks=True).post("/accounts/login/")
        assert response.status_code == 403
        body, header = _nonce(response)
        assert body is not None
        assert body == header


def test_the_deployment_checks_find_the_nonce_reaches_templates():
    """Django's deployment checks warn when the policy names a nonce
    and no context processor hands it to templates. The processor puts
    no nonce in the header of a page that renders none, as the policy
    the login page is sent shows."""
    found = [
        message.id
        for message in run_checks(
            tags=[Tags.security], include_deployment_checks=True
        )
    ]
    assert "security.W027" not in found


@pytest.fixture
def credentials(monkeypatch):
    """Keys to sign with; nothing is sent anywhere."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-access-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret-key")


def _allows(sources, url):
    """Whether a CSP source list allows *url*: the same scheme and
    host, and a path that is the source's or below it."""
    parts = urlsplit(url)
    for source in sources:
        allowed = urlsplit(source)
        if (allowed.scheme, allowed.netloc) != (parts.scheme, parts.netloc):
            continue
        if allowed.path in ("", "/") or parts.path == allowed.path:
            return True
        if allowed.path.endswith("/") and parts.path.startswith(allowed.path):
            return True
    return False


@pytest.mark.usefixtures("credentials")
@pytest.mark.parametrize(
    ("bucket", "region", "endpoint"),
    [
        ("catalog-media", "us-east-1", None),
        ("catalog-media", "eu-west-2", None),
        ("catalog.media.example", "us-east-1", None),
        ("catalog.media.example", "eu-west-2", None),
        ("catalog-media", "us-east-1", "http://s3.otzar.localhost:9000"),
        ("catalog-media", "us-east-1", "https://objects.example.org/"),
    ],
)
def test_the_policy_allows_the_links_to_the_media_bucket(
    bucket, region, endpoint
):
    """The links are made the way settings.STORAGES makes them."""
    storage = S3Storage(
        bucket_name=bucket,
        region_name=region,
        endpoint_url=endpoint,
        signature_version="s3v4",
        querystring_auth=True,
    )
    url = storage.url("title-pages/2026/a-title-page.jpg")
    sources = media_sources(bucket, region, endpoint)
    assert _allows(sources, url), (url, sources)
    assert not _allows(sources, url.replace(bucket, "another-bucket"))


def test_without_a_media_bucket_images_come_from_this_site_alone():
    assert media_sources("", "us-east-1", None) == []


def _markup_files():
    for pattern in ("*.html", "*.py"):
        for path in sorted(ROOT.rglob(pattern)):
            parts = set(path.relative_to(ROOT).parts)
            if SKIP & parts or "tests" in parts or "migrations" in parts:
                continue
            if path.suffix == ".py" and "templatetags" not in parts:
                text = path.read_text(encoding="utf-8")
                if "html" not in text:
                    continue
            yield path


# What the policy refuses in markup: a <script> element with no src, an
# on* event attribute, and a style attribute, in a tag that may run over
# several lines. Alpine's own attributes (x-on:click, @click, :style)
# are not these.
REFUSED = re.compile(
    r"<script(?![^>]*\ssrc=)[^>]*>"
    r"|<[a-zA-Z][^>]*\s(?:on[a-z]+|style)\s*="
)


def test_no_markup_carries_what_the_policy_refuses():
    found = []
    for path in _markup_files():
        text = path.read_text(encoding="utf-8")
        for match in REFUSED.finditer(text):
            number = text.count("\n", 0, match.end()) + 1
            tag = " ".join(match[0].split())
            found.append(f"{path.relative_to(ROOT)}:{number}: {tag}")
    assert not found, "\n".join(found)
