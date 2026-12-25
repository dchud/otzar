"""The page of a work issued in parts: what it lays out, who can read
it, and what a series that is not one does instead."""

import pytest
from django.utils.html import strip_tags

from catalog import sets
from catalog.models import Record, Series, SeriesVolume


@pytest.fixture
def talmud(db):
    return Series.objects.create(title="Talmud Bavli", kind=Series.KIND_WORK)


def _hold(series, number, title="Talmud Bavli", **fields):
    record = Record.objects.create(title=title, **fields)
    SeriesVolume.objects.create(
        series=series, record=record, volume_number=number
    )
    return record


def _lack(series, *numbers):
    for number in numbers:
        SeriesVolume.objects.create(
            series=series, volume_number=number, held=False
        )


def _text(response):
    return " ".join(strip_tags(response.content.decode()).split())


class TestMissing:
    def test_volumes_entered_as_not_held(self, talmud):
        _hold(talmud, "1")
        _lack(talmud, "2", "3", "5")
        _hold(talmud, "4")
        found = sets.missing(talmud)
        assert (str(found), found.count) == ("2–3, 5", 3)

    def test_numbers_between_two_others_count_too(self, talmud):
        for number in ("1", "4", "10"):
            _hold(talmud, number)
        found = sets.missing(talmud)
        assert (str(found), found.count) == ("2–3, 5–9", 7)

    def test_the_rest_of_a_set_whose_total_is_known(self, talmud):
        talmud.total_volumes = 8
        for number in ("2", "3"):
            _hold(talmud, number)
        found = sets.missing(talmud)
        assert (str(found), found.count) == ("1, 4–8", 6)

    def test_a_set_numbered_past_its_total(self, talmud):
        """Six yearbooks, numbered by their years."""
        talmud.total_volumes = 6
        for number in ("1980", "1982"):
            _hold(talmud, number)
        assert str(sets.missing(talmud)) == "1981"

    def test_a_volume_with_no_number_in_its_name(self, talmud):
        _hold(talmud, "1")
        _lack(talmud, "Index")
        found = sets.missing(talmud)
        assert (str(found), found.count) == ("Index", 1)

    def test_a_complete_set_lacks_nothing(self, talmud):
        for number in ("1", "2", "Index"):
            _hold(talmud, number)
        found = sets.missing(talmud)
        assert (str(found), found.count) == ("", 0)

    def test_a_set_with_no_volumes(self, talmud):
        assert sets.missing(talmud).count == 0

    def test_numbers_far_apart(self, talmud):
        """Counted from the ends, not by listing what is between them."""
        _hold(talmud, "1")
        _hold(talmud, "1" + "0" * 30)
        assert sets.missing(talmud).count == 10**30 - 2


class TestTheSetPage:
    def test_anyone_can_read_it(self, client, talmud):
        _hold(talmud, "3", volume_part_title="Pesahim")
        _lack(talmud, "1", "2")
        response = client.get(f"/browse/series/{talmud.pk}/")
        assert response.status_code == 200
        text = _text(response)
        assert "Set · 1 volume in the catalog" in text
        assert "Missing: 1–2" in text
        # The part says which volume it is; the set's title is the page's.
        assert "3 Pesahim" in text
        assert "Edit" not in text

    def test_a_volume_with_a_title_of_its_own_keeps_it(self, client, talmud):
        _hold(talmud, "1", title="Berakhot", volume_part_title="Perek 1")
        page = client.get(f"/browse/series/{talmud.pk}/")
        assert "Berakhot : Perek 1" in _text(page)

    def test_the_volumes_are_in_order(self, client, talmud):
        for number in ("10", "2", "Index", "1"):
            _hold(talmud, number)
        volumes = client.get(f"/browse/series/{talmud.pk}/").context["volumes"]
        assert [v.number for v in volumes.numbered] == [
            "1",
            "2",
            "10",
            "Index",
        ]

    def test_records_without_a_place_come_after(self, client, talmud):
        _hold(talmud, "1")
        Record.objects.create(title="Sukkah").series.add(talmud)
        page = client.get(f"/browse/series/{talmud.pk}/")
        text = _text(page)
        assert "Set · 2 volumes in the catalog" in text
        assert text.index("Volumes without a number") < text.index("Sukkah")

    def test_a_record_whose_title_has_no_slug(self, client, talmud):
        record = _hold(talmud, "1", title="????")
        assert record.slug == ""
        html = client.get(f"/browse/series/{talmud.pk}/").content.decode()
        assert f'href="/catalog/{record.record_id}/-/"' in html

    def test_each_missing_volume_is_set_apart(self, client, talmud):
        """Two names in Hebrew, with a comma between them, keep their
        order in a line read left to right."""
        _hold(talmud, "1")
        _lack(talmud, "3", "מפתח", "אינדקס")
        html = client.get(f"/browse/series/{talmud.pk}/").content.decode()
        assert (
            "Missing: <bdi>2–3</bdi>, "
            '<bdi dir="rtl" lang="he">אינדקס</bdi>, '
            '<bdi dir="rtl" lang="he">מפתח</bdi></p>'
        ) in html

    def test_a_volume_held_without_a_record(self, client, talmud):
        SeriesVolume.objects.create(series=talmud, volume_number="7")
        page = client.get(f"/browse/series/{talmud.pk}/")
        assert "7 No record" in _text(page)

    def test_a_volume_with_a_record_and_no_copy(self, client, talmud):
        """The catalog has the record, and the collection lacks the
        book: it is missing, and its record is listed in its place."""
        _hold(talmud, "1", volume_part_title="Berakhot")
        lacked = _hold(talmud, "2", volume_part_title="Shabbat")
        SeriesVolume.objects.filter(record=lacked).update(held=False)
        page = client.get(f"/browse/series/{talmud.pk}/")
        text = _text(page)
        assert "Missing: 2" in text
        assert "1 Berakhot 2 Shabbat not held" in text
        html = page.content.decode()
        assert f'href="/catalog/{lacked.record_id}/{lacked.slug}/"' in html

    def test_a_publishers_series_opens_its_records(self, client, db):
        series = Series.objects.create(title="ArtScroll")
        response = client.get(f"/browse/series/{series.pk}/")
        assert response.status_code == 302
        assert response.url == f"/?series={series.pk}"

    @pytest.mark.parametrize("pk", ["999", "9" * 30])
    def test_a_series_there_is_none_of(self, client, db, pk):
        assert client.get(f"/browse/series/{pk}/").status_code == 404

    def test_someone_logged_in_is_offered_the_forms(
        self, client, talmud, django_user_model
    ):
        client.force_login(django_user_model.objects.create_user("cataloger"))
        html = client.get(f"/browse/series/{talmud.pk}/").content.decode()
        assert f'href="/ingest/series/{talmud.pk}/"' in html


class TestLinksToASeries:
    """A reader who is not logged in can follow every one of them."""

    def _record_page(self, client, record):
        return client.get(
            f"/catalog/{record.record_id}/{record.slug}/"
        ).content.decode()

    def test_a_set_opens_its_page_from_the_record(self, client, talmud):
        record = _hold(talmud, "1")
        Record.objects.create(title="Sukkah").series.add(talmud)
        html = self._record_page(client, record)
        assert f'href="/browse/series/{talmud.pk}/"' in html
        assert f'href="/browse/series/{talmud.pk}/#unnumbered"' in html
        assert "/ingest/series/" not in html

    def test_a_publishers_series_opens_its_records(self, client, db):
        series = Series.objects.create(title="ArtScroll")
        record = Record.objects.create(title="Bereshit")
        record.series.add(series)
        html = self._record_page(client, record)
        assert f'href="/?series={series.pk}"' in html
        assert "/ingest/series/" not in html

    def test_the_browse_preview_opens_the_set(self, client, talmud):
        _hold(talmud, "1")
        html = client.get(
            f"/browse/series/preview/?value={talmud.pk}"
        ).content.decode()
        assert f'href="/browse/series/{talmud.pk}/"' in html
        assert "/ingest/series/" not in html

    def test_the_forms_are_a_link_away_for_someone_logged_in(
        self, client, django_user_model
    ):
        """From a publisher's series too, which may be a set filed
        wrongly."""
        client.force_login(django_user_model.objects.create_user("cataloger"))
        series = Series.objects.create(title="ArtScroll")
        Record.objects.create(title="Bereshit").series.add(series)
        forms = f'href="/ingest/series/{series.pk}/"'
        for path in (
            f"/?series={series.pk}",
            f"/browse/series/preview/?value={series.pk}",
        ):
            assert forms in client.get(path).content.decode()
