import gzip
import posixpath
import re
from pathlib import Path

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.files.base import ContentFile
from django.test import Client

from catalog.models import Author, Record, Subject


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def sample_record(db):
    record = Record.objects.create(
        title="משנה תורה",
        title_romanized="Mishneh Torah",
        subtitle="ספר המדע",
        language="heb",
        date_of_publication=1480,
        notes="First printed edition.",
        source_marc={
            "leader": "00000nam a2200000 a 4500",
            "fields": [
                {"001": "990001"},
                {
                    "245": {
                        "ind1": "1",
                        "ind2": "0",
                        "subfields": [
                            {"a": "משנה תורה /"},
                            {"c": "רמבם."},
                        ],
                    }
                },
            ],
        },
    )
    author = Author.objects.create(name="רמבם", name_romanized="Maimonides")
    record.authors.add(author)
    return record


@pytest.mark.django_db
class TestRecordDetailView:
    def test_record_detail_loads(self, client, sample_record):
        url = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        response = client.get(url)
        assert response.status_code == 200

    def test_correct_template_used(self, client, sample_record):
        url = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        response = client.get(url)
        assert "catalog/record_detail.html" in [
            t.name for t in response.templates
        ]

    def test_record_data_displayed(self, client, sample_record):
        url = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        response = client.get(url)
        content = response.content.decode()
        assert "משנה תורה" in content
        assert "Mishneh Torah" in content
        assert "Maimonides" in content
        assert "Hebrew" in content
        assert "1480" in content
        assert "First printed edition." in content

    def test_redirect_from_no_slug_url(self, client, sample_record):
        url = f"/catalog/{sample_record.record_id}/"
        response = client.get(url)
        assert response.status_code == 302
        assert sample_record.slug in response["Location"]

    def test_404_for_nonexistent_record(self, client, db):
        response = client.get("/catalog/otzar-ZZZZZZ/some-slug/")
        assert response.status_code == 404

    def test_marc_section_rendered(self, client, sample_record):
        url = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        response = client.get(url)
        content = response.content.decode()
        assert "245" in content
        assert "View source MARC" in content


@pytest.mark.django_db
class TestRecordDetailSameSubject:
    """Records sharing a subject heading with this one, ranked by how
    many subjects they share -- the next most useful related list
    after series siblings, for a collection organized by subject."""

    def _url(self, record):
        return f"/catalog/{record.record_id}/{record.slug}/"

    @pytest.fixture
    def record(self, db):
        record = Record.objects.create(title="Guide for the Perplexed")
        subject_a = Subject.objects.create(heading="Jewish philosophy")
        subject_b = Subject.objects.create(heading="Medieval philosophy")
        record.subjects.add(subject_a, subject_b)
        return record, subject_a, subject_b

    def test_lists_a_record_sharing_a_subject(self, client, record):
        record, subject_a, _subject_b = record
        other = Record.objects.create(title="Mishneh Torah")
        other.subjects.add(subject_a)

        response = client.get(self._url(record))

        assert other in list(response.context["same_subject"])
        assert "Other works on the same subjects" in response.content.decode()

    def test_excludes_the_record_itself(self, client, record):
        record, _subject_a, _subject_b = record

        response = client.get(self._url(record))

        assert record not in list(response.context["same_subject"])

    def test_orders_by_number_of_shared_subjects(self, client, record):
        record, subject_a, subject_b = record
        shares_both = Record.objects.create(title="Shares both subjects")
        shares_both.subjects.add(subject_a, subject_b)
        shares_one = Record.objects.create(title="Shares one subject")
        shares_one.subjects.add(subject_a)

        response = client.get(self._url(record))

        same_subject = list(response.context["same_subject"])
        assert same_subject.index(shares_both) < same_subject.index(shares_one)

    def test_omits_the_section_for_a_record_without_subjects(self, client, db):
        record = Record.objects.create(title="No subjects assigned")

        response = client.get(self._url(record))

        assert "same_subject" in response.context
        assert len(response.context["same_subject"]) == 0
        assert (
            "Other works on the same subject" not in response.content.decode()
        )

    def test_caps_the_list_at_ten(self, client, record):
        record, subject_a, _subject_b = record
        for i in range(12):
            other = Record.objects.create(title=f"Related work {i}")
            other.subjects.add(subject_a)

        response = client.get(self._url(record))

        assert len(response.context["same_subject"]) == 10


@pytest.mark.django_db
class TestHeaderSearchBox:
    """base.html carries a search form in the header, so a query can
    be sent from wherever a reader lands, not only from /search/."""

    def test_present_on_the_home_page(self, client):
        response = client.get("/")
        content = response.content.decode()
        assert 'action="/search/"' in content
        assert 'name="q"' in content
        assert 'dir="auto"' in content

    def test_present_on_a_record_page(self, client, sample_record):
        url = f"/catalog/{sample_record.record_id}/{sample_record.slug}/"
        response = client.get(url)
        content = response.content.decode()
        assert 'action="/search/"' in content
        assert 'name="q"' in content

    def test_does_not_assume_left_to_right_input(self, client):
        response = client.get("/")
        content = response.content.decode()
        assert 'id="nav-search-input"' in content
        # The header input carries dir="auto"; check it sits on the
        # same element rather than merely appearing somewhere in the
        # page.
        start = content.index('id="nav-search-input"')
        tag = content[max(0, start - 200) : start + 200]
        assert 'dir="auto"' in tag


@pytest.mark.django_db
class TestRecordDetailImages:
    """The sidebar shows the cover and the scanned title page below it.

    They answer different questions: the cover is stock art for the
    edition, the title page is a photograph of this physical copy. A
    collection of old books needs both on screen, not one standing in
    for the other.
    """

    def _url(self, record):
        return f"/catalog/{record.record_id}/{record.slug}/"

    def test_neither_image_renders_when_absent(self, client, sample_record):
        response = client.get(self._url(sample_record))
        content = response.content.decode()
        assert "Cover of" not in content
        assert "Title page of" not in content

    def test_title_page_image_shown_without_a_cover(
        self, client, sample_record, tmp_path, settings
    ):
        settings.MEDIA_ROOT = str(tmp_path)
        from catalog.models import TitlePageImage

        image = TitlePageImage(record=sample_record, staged=False)
        image.image.save(
            "title.jpg", ContentFile(b"fake jpeg data"), save=True
        )

        response = client.get(self._url(sample_record))
        content = response.content.decode()
        assert "Cover of" not in content
        assert f'alt="Title page of {sample_record.title}"' in content
        assert image.image.url in content

    def test_cover_and_title_page_image_both_shown(
        self, client, sample_record, tmp_path, settings
    ):
        settings.MEDIA_ROOT = str(tmp_path)
        from catalog.models import RecordCover, TitlePageImage

        cover = RecordCover.store(
            sample_record,
            "https://covers.example/edition.jpg",
            b"fake cover bytes",
        )
        image = TitlePageImage(record=sample_record, staged=False)
        image.image.save(
            "title.jpg", ContentFile(b"fake jpeg data"), save=True
        )

        response = client.get(self._url(sample_record))
        content = response.content.decode()
        assert 'alt="Cover of' in content
        assert f'alt="Title page of {sample_record.title}"' in content
        # The image is served from local media, not the third-party URL
        # it was fetched from.
        assert cover.image.url in content
        assert "covers.example" not in content
        # The title page appears after the cover, so it renders below it.
        assert content.index("Cover of") < content.index("Title page of")


@pytest.mark.django_db
class TestResponseCompression:
    """Dynamic responses are gzipped for clients that accept it.

    Cataloguing happens at the shelves on whatever wifi is there, and
    the pages that matter most there are the largest: a candidate list
    carrying twenty MARC records is mostly repeated markup and repeated
    field tags, which is what gzip removes best.
    """

    def _url(self, record):
        return f"/catalog/{record.record_id}/{record.slug}/"

    def test_gzipped_when_the_client_accepts_it(self, client, sample_record):
        response = client.get(
            self._url(sample_record), headers={"accept-encoding": "gzip"}
        )
        assert response.status_code == 200
        assert response.headers["Content-Encoding"] == "gzip"
        body = gzip.decompress(response.content).decode()
        assert "<!DOCTYPE html>" in body
        assert "Mishneh Torah" in body

    def test_not_gzipped_when_the_client_does_not_accept_it(
        self, client, sample_record
    ):
        response = client.get(self._url(sample_record))
        assert "Content-Encoding" not in response.headers
        assert "<!DOCTYPE html>" in response.content.decode()

    def test_compression_is_worth_the_round_trip(self, client, sample_record):
        plain = client.get(self._url(sample_record)).content
        packed = client.get(
            self._url(sample_record), headers={"accept-encoding": "gzip"}
        ).content
        assert len(packed) < len(plain) / 2

    def test_varies_on_accept_encoding(self, client, sample_record):
        response = client.get(
            self._url(sample_record), headers={"accept-encoding": "gzip"}
        )
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_csrf_token_differs_between_renders(self, client):
        """The property that makes compressing these pages safe.

        Compressing a response that carries a secret alongside
        attacker-influenced text can leak the secret through the
        response length, one guessed character at a time -- the BREACH
        attack. Django masks the CSRF token with a fresh random pad on
        every render, so the token bytes in the HTML never repeat and a
        guess cannot compress against them. If two renders produced the
        same token text that defence would be gone, and compression
        would have to go with it.
        """
        first = client.get("/accounts/login/").content.decode()
        second = client.get("/accounts/login/").content.decode()
        pattern = r'name="csrfmiddlewaretoken" value="([^"]+)"'
        first_tokens = re.findall(pattern, first)
        second_tokens = re.findall(pattern, second)
        assert first_tokens, "expected a CSRF token on the page"
        assert first_tokens != second_tokens


class TestMiddlewareOrder:
    GZIP = "django.middleware.gzip.GZipMiddleware"
    WHITENOISE = "whitenoise.middleware.WhiteNoiseMiddleware"

    def test_gzip_is_installed(self):
        assert self.GZIP in settings.MIDDLEWARE

    def test_gzip_sits_below_whitenoise(self):
        """WhiteNoise answers static requests before gzip is reached.

        WhiteNoise compresses static files once, when they are
        collected, and serves the stored ``.gz``/``.br`` sibling. Gzip
        placed above it would redo that work on every request in every
        worker and throw the result away. Below it, WhiteNoise
        short-circuits the static request and gzip never sees it.
        """
        order = settings.MIDDLEWARE
        assert order.index(self.WHITENOISE) < order.index(self.GZIP)

    def test_gzip_wraps_the_middleware_that_writes_bodies(self):
        """Compression happens last on the way out.

        Anything that edits the response body has to see it
        uncompressed, so gzip must wrap those middleware rather than
        run inside them.
        """
        order = settings.MIDDLEWARE
        gzip_at = order.index(self.GZIP)
        assert gzip_at < order.index(
            "django.middleware.common.CommonMiddleware"
        )
        assert gzip_at < order.index(
            "django.middleware.csrf.CsrfViewMiddleware"
        )
        assert gzip_at < order.index("otzar.middleware.SitePasswordMiddleware")

    def test_static_files_are_compressed_at_collect_time(self):
        """Static bytes are shrunk once, not once per request."""
        backend = settings.STORAGES["staticfiles"]["BACKEND"]
        assert backend == "whitenoise.storage.CompressedStaticFilesStorage"


class TestVendoredScripts:
    """Interactivity is served from this application, not a CDN.

    HTMX and Alpine drive the whole ingest workflow -- barcode
    scanning, queue polling, every htmx swap. Loaded from a third-party
    host they fail silently on a bad connection: the page renders and
    nothing responds. Served from here they share the fate of the page
    that needs them.
    """

    HTMX = "vendor/htmx-2.0.4.min.js"
    ALPINE = "vendor/alpine-3.14.8.min.js"

    def template_files(self):
        base = Path(settings.BASE_DIR)
        roots = [base / "templates"]
        for config in apps.get_app_configs():
            path = Path(config.path)
            if base in path.parents:
                roots.append(path / "templates")
        found = []
        for root in roots:
            if root.is_dir():
                found.extend(sorted(root.rglob("*.html")))
        assert found, "no templates found to check"
        return found

    def test_no_template_loads_assets_from_another_host(self):
        tag = re.compile(
            r"<(?:script|link)\b[^>]*>", re.IGNORECASE | re.DOTALL
        )
        external = re.compile(
            r"""(?:src|href)\s*=\s*["'](?:[a-z]+:)?//""", re.IGNORECASE
        )
        offenders = []
        for path in self.template_files():
            text = path.read_text(encoding="utf-8")
            for match in tag.finditer(text):
                if external.search(match.group(0)):
                    offenders.append(f"{path.name}: {match.group(0)}")
        assert offenders == [], (
            "templates load scripts or stylesheets from another host: "
            + "; ".join(offenders)
        )

    def test_base_template_references_the_pinned_files(self):
        text = (Path(settings.BASE_DIR) / "templates" / "base.html").read_text(
            encoding="utf-8"
        )
        assert self.HTMX in text
        assert self.ALPINE in text

    def test_vendored_files_are_on_the_static_path(self):
        for path in (self.HTMX, self.ALPINE):
            assert finders.find(path), f"{path} is not a findable static file"

    def test_vendored_files_carry_the_versions_they_are_named_for(self):
        htmx = Path(finders.find(self.HTMX)).read_text(encoding="utf-8")
        alpine = Path(finders.find(self.ALPINE)).read_text(encoding="utf-8")
        assert 'version:"2.0.4"' in htmx
        assert '"3.14.8"' in alpine

    def test_provenance_is_recorded_next_to_the_files(self):
        """An upgrade should be a decision, not an excavation."""
        record = (
            Path(settings.BASE_DIR) / "static" / "vendor" / "SOURCES.md"
        ).read_text(encoding="utf-8")
        for needle in (
            "htmx-2.0.4.min.js",
            "alpine-3.14.8.min.js",
            "https://unpkg.com/htmx.org@2.0.4",
            "https://unpkg.com/alpinejs@3.14.8/dist/cdn.min.js",
        ):
            assert needle in record


class TestVendoredFonts:
    """The faces are served from the site, like the scripts, and each
    one the stylesheet names has to be a file that is actually there."""

    STYLESHEET = Path(settings.BASE_DIR) / "assets" / "input.css"
    FONTS = Path(settings.BASE_DIR) / "static" / "vendor" / "fonts"

    def font_urls(self):
        text = self.STYLESHEET.read_text(encoding="utf-8")
        urls = re.findall(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", text)
        assert urls, "the stylesheet declares no font files"
        return urls

    def test_every_face_the_stylesheet_declares_is_a_static_file(self):
        # The built stylesheet is served from static/css/, so its
        # relative URLs resolve from there.
        for url in self.font_urls():
            path = posixpath.normpath(posixpath.join("css", url))
            assert finders.find(path), f"{url} is not served"

    def test_the_preloaded_face_is_one_the_stylesheet_declares(self):
        base = (Path(settings.BASE_DIR) / "templates" / "base.html").read_text(
            encoding="utf-8"
        )
        preloads = re.findall(
            r"""<link rel="preload" href="{% static '([^']+)' %}\"""", base
        )
        assert preloads, "base.html preloads no font"
        declared = {
            posixpath.normpath(posixpath.join("css", url))
            for url in self.font_urls()
        }
        for path in preloads:
            assert path in declared, path

    def test_provenance_and_licence_sit_beside_every_font(self):
        record = (
            Path(settings.BASE_DIR) / "static" / "vendor" / "SOURCES.md"
        ).read_text(encoding="utf-8")
        fonts = sorted(self.FONTS.glob("*.woff2"))
        assert fonts, "no fonts are vendored"
        for font in fonts:
            assert f"`{font.name}`" in record, font.name
        for licence in (
            "source-sans-3-LICENSE.md",
            "source-code-pro-LICENSE.md",
            "assistant-OFL.txt",
        ):
            assert (self.FONTS / licence).is_file(), licence
            assert licence in record, licence
