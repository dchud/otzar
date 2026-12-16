"""End-to-end tests for public browsing workflows."""

import pytest
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import index_record
from tests.e2e.conftest import search_results


@pytest.mark.django_db(transaction=True)
class TestHomePage:
    def test_home_loads(self, page, live_server):
        page.goto(live_server.url)
        expect(page.locator("h1")).to_contain_text("Catalog")

    def test_search_bar_present(self, page, live_server):
        page.goto(live_server.url)
        expect(
            page.locator("header").get_by_role(
                "searchbox", name="Search the catalog"
            )
        ).to_be_visible()

    def test_browse_links_present(self, page, live_server):
        page.goto(live_server.url)
        expect(page.get_by_role("link", name="Authors")).to_be_visible()
        expect(page.get_by_role("link", name="Titles")).to_be_visible()
        expect(page.get_by_role("link", name="Subjects")).to_be_visible()

    def test_records_are_listed_newest_first(
        self, page, live_server, sample_record
    ):
        newer = Record.objects.create(title="Added later")
        index_record(newer)
        page.goto(live_server.url)
        titles = search_results(page).get_by_role("heading", level=2)
        expect(titles.first).to_have_text("Added later")
        expect(titles.nth(1)).to_have_text("The social life of information")


@pytest.mark.django_db(transaction=True)
class TestBrowseViews:
    def test_browse_index(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/browse/")
        expect(page.locator("h1")).to_contain_text("Browse")

    def test_author_browse_shows_authors(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/authors/")
        expect(
            page.get_by_role("link", name="Brown, John Seely")
        ).to_be_visible()

    def test_author_browse_is_clickable(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/authors/")
        page.click("text=Brown, John Seely")
        # Should navigate to author detail
        expect(page.locator("h1")).to_contain_text("Brown, John Seely")
        expect(
            page.locator("text=The social life of information")
        ).to_be_visible()

    def test_subject_browse_shows_subjects(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/subjects/")
        expect(page.locator("text=Information society")).to_be_visible()

    def test_subject_browse_is_clickable(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/subjects/")
        page.click("text=Information society")
        expect(page.locator("h1")).to_contain_text("Information society")

    def test_title_browse_is_clickable(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/browse/titles/")
        page.click("text=The social life of information")
        # Should navigate to record detail
        expect(page.locator("h1")).to_contain_text(
            "The social life of information"
        )

    def test_publisher_browse_is_clickable(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/publishers/")
        expect(
            page.locator("text=Harvard Business School Press")
        ).to_be_visible()

    def test_location_browse_is_clickable(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/locations/")
        expect(page.locator("text=Floor 1, Shelf A")).to_be_visible()

    def test_place_browse_shows_places(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/browse/places/")
        expect(page.locator("h1")).to_contain_text("Places of Publication")
        expect(page.locator("text=Boston")).to_be_visible()
        expect(page.locator("text=1 record")).to_be_visible()

    def test_place_browse_is_clickable(self, page, live_server, sample_record):
        page.goto(f"{live_server.url}/browse/places/")
        page.click("text=Boston")
        expect(page.locator("h1")).to_contain_text("Boston")
        expect(
            page.locator("text=The social life of information")
        ).to_be_visible()

    def test_browse_index_has_places_link(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/browse/")
        expect(page.get_by_role("link", name="Places")).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestRecordDetail:
    def test_record_detail_shows_all_fields(
        self, page, live_server, sample_record
    ):
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )
        expect(page.locator("h1")).to_contain_text(
            "The social life of information"
        )
        # Authors — use first() since name may appear in both original and romanized
        expect(
            page.get_by_role("link", name="Brown, John Seely").first
        ).to_be_visible()
        expect(
            page.get_by_role("link", name="Duguid, Paul").first
        ).to_be_visible()
        # Subjects
        expect(page.locator("text=Information society")).to_be_visible()
        # Identifiers
        expect(page.locator("text=0875847625")).to_be_visible()

    def test_record_detail_shows_language_name(
        self, page, live_server, sample_record
    ):
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )
        language = page.locator("h2", has_text="Language").locator(
            "xpath=following-sibling::p[1]"
        )
        expect(language).to_have_text("English")

    def test_record_detail_shows_bibliographic_language_name(
        self, page, live_server, german_record
    ):
        """``ger`` is the MARC code for German and has no ISO 639-3 alpha_3."""
        page.goto(
            f"{live_server.url}/catalog/{german_record.record_id}/{german_record.slug}/"
        )
        language = page.locator("h2", has_text="Language").locator(
            "xpath=following-sibling::p[1]"
        )
        expect(language).to_have_text("German")

    def test_record_detail_redirect_without_slug(
        self, page, live_server, sample_record
    ):
        page.goto(f"{live_server.url}/catalog/{sample_record.record_id}/")
        # Should redirect to URL with slug
        expect(page).to_have_url(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )

    def test_record_detail_404(self, page, live_server, sample_record):
        resp = page.goto(f"{live_server.url}/catalog/otzar-nonexistent/")
        assert resp.status == 404


@pytest.mark.django_db(transaction=True)
class TestRecordDetailSameSubject:
    def test_shows_and_links_to_a_record_sharing_a_subject(
        self, page, live_server, sample_record
    ):
        subject = sample_record.subjects.get(heading="Information society")
        related = Record.objects.create(title="Community of Practice")
        related.subjects.add(subject)

        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )

        expect(
            page.get_by_role(
                "heading", name="Other works on the same subjects"
            )
        ).to_be_visible()

        page.get_by_role("link", name="Community of Practice").click()
        expect(page.locator("h1")).to_contain_text("Community of Practice")

    def test_omits_the_section_when_nothing_shares_a_subject(
        self, page, live_server, sample_record
    ):
        page.goto(
            f"{live_server.url}/catalog/{sample_record.record_id}/{sample_record.slug}/"
        )

        expect(
            page.get_by_role("heading", name="Other works on the same subject")
        ).to_have_count(0)
