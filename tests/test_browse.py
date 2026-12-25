"""The browse lists: what each holds, its order, and where an entry goes."""

import pytest

from catalog import browse
from catalog.models import (
    Author,
    Location,
    Publisher,
    Record,
    Series,
    SeriesVolume,
    Subject,
)


def _rows(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return response.context["found"].rows


def _headings(client, path):
    return [row.entry.heading for row in _rows(client, path)]


@pytest.fixture
def library(db):
    """Two records that share everything but a place and a decade, and a
    heading of each kind with no record under it."""
    author = Author.objects.create(
        name="Twersky, Isadore", name_romanized="טברסקי, יצחק"
    )
    subject = Subject.objects.create(heading="Jewish law")
    publisher = Publisher.objects.create(name="Magnes")
    shelf = Location.objects.create(label="Study 1")
    series = Series.objects.create(title="Harvard Judaic texts")
    records = [
        Record.objects.create(
            title=title, date_of_publication=year, place_of_publication=place
        )
        for title, year, place in (
            ("Rabad of Posquières", 1962, "Cambridge"),
            ("Mishneh Torah", 1980, "New Haven"),
        )
    ]
    for record in records:
        record.authors.add(author)
        record.subjects.add(subject)
        record.publishers.add(publisher)
        record.locations.add(shelf)
        record.series.add(series)
    Author.objects.create(name="Nobody")
    Subject.objects.create(heading="Nothing")
    Publisher.objects.create(name="No one")
    Series.objects.create(title="No series")
    Location.objects.create(label="Empty")
    return records


def test_browse_opens_on_the_authors(client, db):
    response = client.get("/browse/")
    assert response.status_code == 302
    assert response.url == "/browse/authors/"


@pytest.mark.parametrize("key", browse.LISTS)
def test_an_empty_catalog_says_so(client, db, key):
    response = client.get(f"/browse/{key}/")
    assert "The catalog has no" in response.content.decode()


def test_an_unknown_list_is_not_found(client, db):
    assert client.get("/browse/nonsense/").status_code == 404
    assert client.get("/browse/nonsense/preview/").status_code == 404


@pytest.mark.parametrize(
    "key,expected",
    [
        ("authors", [("Twersky, Isadore", 2)]),
        ("titles", [("Mishneh Torah", None), ("Rabad of Posquières", None)]),
        ("subjects", [("Jewish law", 2)]),
        ("series", [("Harvard Judaic texts", 2)]),
        ("publishers", [("Magnes", 2)]),
        ("places", [("Cambridge", 1), ("New Haven", 1)]),
        ("dates", [("1960s", 1), ("1980s", 1)]),
        ("shelves", [("Study 1", 2)]),
    ],
)
def test_a_list_holds_the_headings_with_records(
    client, library, key, expected
):
    rows = _rows(client, f"/browse/{key}/")
    assert [(row.entry.heading, row.entry.count) for row in rows] == expected


@pytest.mark.parametrize(
    "key", [key for key in browse.LISTS if key != "dates"]
)
def test_the_size_beside_a_list_is_how_many_it_has(client, library, key):
    shown = browse.LISTS[key]
    assert shown.size() == len(shown.entries())


@pytest.mark.parametrize(
    "key", [key for key in browse.LISTS if key != "titles"]
)
def test_an_entry_opens_the_records_it_counts(client, library, key):
    for row in _rows(client, f"/browse/{key}/"):
        found = client.get(row.url).context["results"]
        assert found.count == row.entry.count
        if key != "dates":
            assert (row.entry.heading) in [
                value.label for _, value in found.chosen
            ]


def test_a_title_opens_its_record(client, library):
    row = _rows(client, "/browse/titles/")[0]
    assert client.get(row.url).context["record"] == library[1]


@pytest.mark.parametrize("key", browse.LISTS)
def test_the_preview_of_an_entry_names_it(client, library, key):
    for row in _rows(client, f"/browse/{key}/"):
        html = client.get(row.preview_url).content.decode()
        assert row.entry.heading in html
        assert "Mishneh Torah" in html or "Rabad" in html


def test_the_preview_of_a_heading_no_longer_there_is_not_found(client, db):
    assert client.get("/browse/authors/preview/?value=1").status_code == 404
    assert client.get("/browse/authors/preview/").status_code == 404


def test_only_staff_are_offered_to_correct_a_heading(
    client, admin_client, library
):
    assert (
        "Edit the author"
        not in client.get("/browse/authors/").content.decode()
    )
    html = admin_client.get("/browse/authors/").content.decode()
    author = Author.objects.get(name="Twersky, Isadore")
    assert f"/admin/catalog/author/{author.pk}/change/" in html


class TestSets:
    @pytest.fixture
    def talmud(self, db):
        series = Series.objects.create(
            title="Talmud Bavli", kind=Series.KIND_WORK
        )
        record = Record.objects.create(title="Pesahim")
        record.series.add(series)
        SeriesVolume.objects.create(
            series=series, record=record, volume_number="1"
        )
        for number in ("2", "3"):
            SeriesVolume.objects.create(
                series=series, volume_number=number, held=False
            )
        return series

    def test_a_set_says_how_many_volumes_are_missing(self, client, talmud):
        html = client.get("/browse/series/").content.decode()
        assert "Set, 2 volumes missing" in html
        assert 'class="entry-count">1<' in html

    def test_a_volume_without_a_number_is_counted_with_the_rest(
        self, client, talmud
    ):
        Record.objects.create(title="Index").series.add(talmud)
        entry = _rows(client, "/browse/series/")[0].entry
        assert (entry.count, entry.missing) == (2, 2)

    def test_a_set_opens_the_page_that_lays_out_its_volumes(
        self, client, talmud
    ):
        row = _rows(client, "/browse/series/")[0]
        assert row.url == f"/browse/series/{talmud.pk}/"

    def test_a_number_left_out_is_missing_as_on_the_sets_page(
        self, client, talmud
    ):
        SeriesVolume.objects.create(
            series=talmud,
            volume_number="9",
            record=Record.objects.create(title="Ninth"),
        )
        entry = _rows(client, "/browse/series/")[0].entry
        page = client.get(f"/browse/series/{talmud.pk}/")
        assert entry.missing == page.context["volumes"].missing.count

    def test_a_set_with_no_records_is_left_out(self, client, talmud):
        """Its volumes are entered, and every one of them is missing."""
        talmud.records.all().delete()
        assert _headings(client, "/browse/series/") == []
        assert browse.LISTS["series"].size() == 0

    def test_a_publishers_series_has_nothing_missing(self, client, library):
        html = client.get("/browse/series/").content.decode()
        assert "missing" not in html


class TestNarrowing:
    @pytest.fixture
    def names(self, db):
        record = Record.objects.create(title="Essays")
        for name, romanized, variants in (
            ("Cohen, Ḥayyim", "", ["Kohen, Chaim"]),
            ("כהן, חיים", "Kohen, Ḥayim", []),
            ("ha-Leṿi, Yehudah", "", []),
            ("Zunz, Leopold", "", []),
        ):
            record.authors.add(
                Author.objects.create(
                    name=name,
                    name_romanized=romanized,
                    variant_names=variants,
                )
            )

    @pytest.mark.parametrize(
        "typed,expected",
        [
            ("cohen hayyim", ["Cohen, Ḥayyim", "כהן, חיים"]),
            ("yehuda", ["ha-Leṿi, Yehudah"]),
            ("tsunts", ["Zunz, Leopold"]),
            # The end of a word is not looked in for how it sounds.
            ("ayyim haim", []),
            ("KOHEN", ["Cohen, Ḥayyim", "כהן, חיים"]),
            ("כהן", ["כהן, חיים"]),
            ("ha-levi", ["ha-Leṿi, Yehudah"]),
            ("halevi", ["ha-Leṿi, Yehudah"]),
            ("yitzhak", []),
            ("?!", []),
        ],
    )
    def test_a_heading_is_found_by_part_of_any_name(
        self, client, names, typed, expected
    ):
        response = client.get("/browse/authors/", {"find": typed})
        rows = response.context["found"].rows
        assert [row.entry.heading for row in rows] == expected

    def test_the_name_it_was_found_by_is_shown(self, client, names):
        rows = _rows(client, "/browse/authors/?find=chaim")
        assert [row.also for row in rows] == ["Kohen, Chaim", "Kohen, Ḥayim"]

    def test_the_list_of_other_spellings_is_not_used(self, client, db):
        for title in ("Moshe", "Moyshe"):
            Record.objects.create(title=title)
        assert _headings(client, "/browse/titles/?find=moshe") == ["Moshe"]

    def test_a_letter_is_read_past_signs_and_accents(self, client, db):
        for title in ('"ʻOlam"', "Ôlam", "Alam"):
            Record.objects.create(title=title)
        assert _headings(client, "/browse/titles/?letter=O") == [
            '"ʻOlam"',
            "Ôlam",
        ]

    def test_a_short_list_has_no_letters(self, client, names):
        page = client.get("/browse/authors/")
        assert page.context["found"].letters == []

    def test_only_letters_in_use_are_links(self, client, db):
        for number in range(browse.PAGE_SIZE):
            Record.objects.create(title=f"Book {number}")
        Record.objects.create(title="אבות")
        latin, hebrew = client.get("/browse/titles/").context["found"].letters
        assert [each.label for each in latin[2] if each.url] == ["B"]
        assert [each.label for each in hebrew[2] if each.url] == ["א"]

    def test_the_pages_keep_what_was_asked_for(self, client, db):
        for number in range(browse.PAGE_SIZE + 1):
            record = Record.objects.create(title="Essays")
            record.subjects.add(
                Subject.objects.create(heading=f"Jews {number}")
            )
        found = client.get(
            "/browse/subjects/?find=jews&letter=J&order=records"
        ).context["found"]
        assert found.next_url == (
            "/browse/subjects/?find=jews&letter=J&order=records&page=2"
        )
        assert len(_rows(client, found.next_url)) == 1


def test_a_title_shows_its_romanized_form_unless_there_is_nothing_in_it(
    client, db
):
    for title, romanized in (("תורה", "Torah"), ("תלמוד", "<>")):
        Record.objects.create(title=title, title_romanized=romanized)
    assert {
        row.entry.heading: row.also for row in _rows(client, "/browse/titles/")
    } == {"תורה": "Torah", "תלמוד": ""}


def test_a_list_takes_the_same_queries_however_long(
    client, db, django_assert_max_num_queries
):
    for number in range(40):
        record = Record.objects.create(title=f"Book {number}")
        record.authors.add(Author.objects.create(name=f"Author {number}"))
    for key in ("authors", "titles"):
        with django_assert_max_num_queries(20):
            client.get(f"/browse/{key}/")
