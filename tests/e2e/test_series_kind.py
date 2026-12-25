"""What a person sees of the two things a series statement can be.

A publisher's line and a work issued in parts arrive in the same MARC
field. The catalog reads them apart, and the difference has to reach the
screen: a work-set shows volumes and the gaps in them, a publisher's
series shows the books that carry it and nothing to complete. Where the
reading is wrong, the page a person notices it on is the page they fix
it on, and the fix has to survive the next record that disagrees.
"""

import pytest
from playwright.sync_api import expect

from catalog.models import Record, Series, SeriesVolume
from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from tests.candidates import named, published_by
from tests.e2e.conftest import add_from_queue, login, search_results

# A publisher's label: nothing in the record names it as a work.
ARTSCROLL_CANDIDATE = {
    "title": "Bereshit /",
    "authors": [named("Scherman, Nosson")],
    "date": "2018",
    "publishers": [published_by("Mesorah Publications", "Brooklyn, N.Y.")],
    "place": "Brooklyn, N.Y.",
    "language": "eng",
    "series_title": "ArtScroll series ;",
    "source_catalog": "LC",
}

# A work in parts: the uniform title names the same work the series
# statement does, which is what says the two are one thing.
TALMUD_CANDIDATE = {
    "title": "Pesahim /",
    "date": "1990",
    "language": "heb",
    "series_title": "Talmud Bavli.",
    "series_volume": "v. 3",
    "uniform_title": {
        "work": "Talmud Bavli",
        "part_name": "Pesahim",
        "source": "130",
    },
    "source_catalog": "NLI",
}


@pytest.fixture
def artscroll_scan(db, staff_user):
    ensure_fts_table()
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9781422617892",
        candidate_records=[ARTSCROLL_CANDIDATE],
        scanned_by=staff_user,
    )


@pytest.fixture
def talmud_scan(db, staff_user):
    ensure_fts_table()
    return ScanResult.objects.create(
        scan_type="isbn",
        isbn="9781422617893",
        candidate_records=[TALMUD_CANDIDATE],
        scanned_by=staff_user,
    )


def record_url(live_server, record):
    return f"{live_server.url}/catalog/{record.record_id}/{record.slug}/"


@pytest.mark.django_db(transaction=True)
class TestConfirmingAPublishersSeries:
    def test_the_record_names_the_series_and_no_volumes(
        self, page, live_server, artscroll_scan
    ):
        login(page, live_server)
        add_from_queue(page, live_server)

        record = Record.objects.get(title="Bereshit")
        page.goto(record_url(live_server, record))

        expect(
            page.get_by_role("link", name="ArtScroll series")
        ).to_be_visible()
        expect(page.get_by_text("Volumes", exact=True)).to_have_count(0)

    def test_the_series_page_offers_nothing_to_complete(
        self, page, live_server, artscroll_scan
    ):
        login(page, live_server)
        add_from_queue(page, live_server)

        series = Series.objects.get(title="ArtScroll series")
        page.goto(f"{live_server.url}/ingest/series/{series.pk}/")

        expect(page.get_by_text("Records in this series")).to_be_visible()
        expect(page.get_by_role("heading", name="Add volumes")).to_have_count(
            0
        )
        expect(page.get_by_text("Missing:")).to_have_count(0)

    def test_browsing_series_counts_it_by_record(
        self, page, live_server, artscroll_scan
    ):
        login(page, live_server)
        add_from_queue(page, live_server)

        page.goto(f"{live_server.url}/browse/series/")

        expect(
            page.get_by_role("link", name="ArtScroll series 1 record")
        ).to_be_visible()

    def test_a_series_left_with_no_records_is_not_listed(
        self, page, live_server, db
    ):
        ensure_fts_table()
        Record.objects.create(title="Bereshit").series.add(
            Series.objects.create(title="ArtScroll series")
        )
        Series.objects.create(title="Mesorah Heritage series")

        page.goto(f"{live_server.url}/browse/series/")

        lists = page.get_by_role("navigation", name="Browse lists")
        expect(lists.get_by_role("link", name="Series")).to_have_text(
            "Series 1"
        )
        entries = page.get_by_role("list", name="Series", exact=True)
        expect(entries.get_by_role("link")).to_have_text(
            ["ArtScroll series 1 record"], use_inner_text=True
        )


@pytest.mark.django_db(transaction=True)
class TestConfirmingAWorkInParts:
    def test_the_series_page_offers_volumes_to_add(
        self, page, live_server, talmud_scan
    ):
        login(page, live_server)
        add_from_queue(page, live_server)

        series = Series.objects.get(title="Talmud Bavli")
        page.goto(f"{live_server.url}/ingest/series/{series.pk}/")

        expect(page.get_by_role("heading", name="Add volumes")).to_be_visible()
        expect(page.get_by_label("Volume specification")).to_be_visible()

    def test_adding_volumes_shows_which_are_not_held(
        self, page, live_server, talmud_scan
    ):
        """A set of four with one in hand leaves three to look for."""
        login(page, live_server)
        add_from_queue(page, live_server)

        series = Series.objects.get(title="Talmud Bavli")
        page.goto(f"{live_server.url}/ingest/series/{series.pk}/")
        page.get_by_label("Volume specification").fill("1-4")
        page.get_by_role("button", name="Add volumes").click()

        expect(page.get_by_text("Missing: 1–2, 4")).to_be_visible()
        expect(page.get_by_role("link", name="3 Pesahim")).to_be_visible()

    @pytest.mark.parametrize(
        "spec, why",
        [
            ("1-20000", "That is more than 500 volumes."),
            ('abc, ח"א', "“abc” is not a volume number."),
            ("-3", "“-3” is not a volume number."),
        ],
    )
    def test_a_spec_that_names_no_volumes_adds_none(
        self, page, live_server, talmud_scan, spec, why
    ):
        login(page, live_server)
        add_from_queue(page, live_server)

        series = Series.objects.get(title="Talmud Bavli")
        page.goto(f"{live_server.url}/ingest/series/{series.pk}/")
        page.get_by_label("Volume specification").fill(spec)
        page.get_by_role("button", name="Add volumes").click()

        expect(page.get_by_role("alert")).to_contain_text(
            f"Nothing was added. {why}"
        )
        expect(page.get_by_label("Volume specification")).to_have_value(spec)
        assert list(
            SeriesVolume.objects.filter(series=series).values_list(
                "volume_number", flat=True
            )
        ) == ["3"]

    def test_every_volume_without_a_number_is_on_the_series_page(
        self, page, live_server, talmud_scan, staff_user
    ):
        """Neither record says which volume it is, and neither is lost."""
        talmud_scan.delete()
        login(page, live_server)
        for part in ("Pesahim", "Sukkah"):
            ScanResult.objects.create(
                scan_type="isbn",
                isbn="9781422617893",
                candidate_records=[
                    {
                        **TALMUD_CANDIDATE,
                        "title": f"{part} /",
                        "series_volume": "",
                    }
                ],
                scanned_by=staff_user,
            )
            add_from_queue(page, live_server)

        record = Record.objects.get(title="Sukkah")
        page.goto(record_url(live_server, record))
        page.get_by_role("link", name="2 without a number").click()

        expect(
            page.get_by_role("heading", name="Volumes without a number")
        ).to_be_visible()
        for part in ("Pesahim", "Sukkah"):
            expect(page.get_by_role("link", name=part)).to_be_visible()


@pytest.mark.django_db(transaction=True)
class TestReadingWithoutAnAccount:
    """The links to a series from a record lead to pages anyone can
    open."""

    @pytest.fixture
    def set_of_three(self, db):
        ensure_fts_table()
        series = Series.objects.create(
            title="Talmud Bavli", kind=Series.KIND_WORK
        )
        for number, part in (("1", "Berakhot"), ("3", "Pesahim")):
            SeriesVolume.objects.create(
                series=series,
                volume_number=number,
                record=Record.objects.create(
                    title="Talmud Bavli", volume_part_title=part
                ),
            )
        Record.objects.create(title="Index").series.add(series)
        return series

    def test_a_set_from_one_of_its_volumes(
        self, page, live_server, set_of_three
    ):
        record = Record.objects.get(volume_part_title="Berakhot")
        page.goto(record_url(live_server, record))
        page.get_by_role("link", name="Talmud Bavli").first.click()

        expect(page.get_by_role("heading", level=1)).to_have_text(
            "Talmud Bavli"
        )
        expect(page.get_by_text("Missing: 2")).to_be_visible()
        expect(page.get_by_role("link", name="Edit")).to_have_count(0)
        volumes = page.get_by_role("list", name="Volumes", exact=True)
        expect(volumes.get_by_role("link")).to_have_text(
            ["1 Berakhot", "3 Pesahim"], use_inner_text=True
        )
        expect(page.get_by_role("link", name="Index")).to_be_visible()

        page.get_by_role("link", name="3 Pesahim").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "Talmud Bavli"
        )
        expect(page.get_by_text("Pesahim")).to_be_visible()

    def test_a_volume_whose_copy_is_not_held(
        self, page, live_server, set_of_three
    ):
        """The catalog has the record of volume 3 and the collection
        lacks the book: both pages show it, and say it is not held."""
        SeriesVolume.objects.filter(volume_number="3").update(held=False)
        record = Record.objects.get(volume_part_title="Berakhot")
        page.goto(record_url(live_server, record))

        expect(page.get_by_text("dashed: not held")).to_be_visible()
        page.get_by_role("link", name="3 not held", exact=True).click()
        expect(page.get_by_text("Pesahim")).to_be_visible()

        page.get_by_role("link", name="Talmud Bavli").first.click()
        expect(page.get_by_text("Missing: 2–3")).to_be_visible()
        volumes = page.get_by_role("list", name="Volumes", exact=True)
        expect(volumes.get_by_role("link")).to_have_text(
            ["1 Berakhot", "3 Pesahim not held"], use_inner_text=True
        )

    def test_a_set_from_the_browse_list(self, page, live_server, set_of_three):
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{live_server.url}/browse/series/")
        page.get_by_role("link", name="Talmud Bavli").click()
        expect(
            page.get_by_text("Set · 3 volumes in the catalog")
        ).to_be_visible()
        page.get_by_role("link", name="Series", exact=True).click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Series")

    def test_a_publishers_series_from_a_record(self, page, live_server, db):
        ensure_fts_table()
        series = Series.objects.create(title="ArtScroll series")
        for title in ("Bereshit", "Shemot"):
            Record.objects.create(title=title).series.add(series)
        page.goto(record_url(live_server, Record.objects.get(title="Shemot")))
        page.get_by_role("link", name="ArtScroll series").click()
        expect(
            page.get_by_role(
                "link", name="Remove filter: Series, ArtScroll series"
            )
        ).to_be_visible()
        expect(search_results(page).get_by_role("listitem")).to_have_count(2)


@pytest.mark.django_db(transaction=True)
class TestCorrectingTheReading:
    def test_a_series_filed_wrongly_is_refiled_from_its_records(
        self, page, live_server, staff_user
    ):
        """A record's series link opens its records, and the page that
        corrects the series is a link away."""
        ensure_fts_table()
        series = Series.objects.create(title="Talmud Bavli")
        record = Record.objects.create(title="Pesahim")
        record.series.add(series)

        login(page, live_server)
        page.goto(record_url(live_server, record))
        page.get_by_role("link", name="Talmud Bavli").click()
        page.get_by_role("link", name="Edit series").click()
        page.get_by_label("Multi-volume work").check()
        page.get_by_role("button", name="Save kind").click()
        page.get_by_role("link", name="Open the set’s page").click()

        expect(
            page.get_by_role("heading", name="Volumes without a number")
        ).to_be_visible()
        expect(page.get_by_role("link", name="Pesahim")).to_be_visible()
        page.get_by_role("link", name="Edit").click()
        expect(page.get_by_label("Multi-volume work")).to_be_checked()

    def test_a_person_can_refile_a_series_and_the_fix_holds(
        self, page, live_server, talmud_scan, staff_user
    ):
        """The correction outlasts a record arriving with the other reading.

        Two unrelated things can share a title, so a person has to be
        able to say a series is a publisher's line even where the copy
        cataloging reads it as a work. Once said, the next record does
        not get to say otherwise.
        """
        ensure_fts_table()
        series = Series.objects.create(
            title="Talmud Bavli", kind=Series.KIND_WORK
        )

        login(page, live_server)
        page.goto(f"{live_server.url}/ingest/series/{series.pk}/")
        page.get_by_label("Publisher's series").check()
        page.get_by_role("button", name="Save kind").click()

        expect(
            page.get_by_text("Recorded as a publisher's series")
        ).to_be_visible()

        add_from_queue(page, live_server)

        series.refresh_from_db()
        assert series.kind == Series.KIND_IMPRINT
        assert series.volumes.count() == 0

        page.goto(f"{live_server.url}/ingest/series/{series.pk}/")
        expect(page.get_by_text("Records in this series")).to_be_visible()
        expect(page.get_by_role("heading", name="Add volumes")).to_have_count(
            0
        )
