"""The catalog's results: matching, filtering, counting, sorting and
paging, and the preview of one record."""

import pytest
from django.test import Client, RequestFactory

from catalog import results
from catalog.models import Author, Location, Publisher, Record, Subject
from catalog.search import ensure_fts_table, index_record, reindex_all


def _selection(path="/", **params):
    return results.Selection.from_request(RequestFactory().get(path, params))


def _record(title, **fields):
    subjects = fields.pop("subjects", ())
    shelves = fields.pop("shelves", ())
    record = Record.objects.create(title=title, **fields)
    for heading in subjects:
        record.subjects.add(Subject.objects.get_or_create(heading=heading)[0])
    for label in shelves:
        record.locations.add(Location.objects.get_or_create(label=label)[0])
    index_record(record)
    return record


def _titles(found):
    return [row.record.title for row in found.rows]


def _facet(found, key):
    return {
        value.label: value
        for facet in found.facets
        if facet.key == key
        for value in (*facet.shown, *facet.more)
    }


@pytest.fixture
def catalog(db):
    ensure_fts_table()
    return {
        "heb_1950": _record(
            "Sefer one",
            language="heb",
            date_of_publication=1953,
            subjects=["Jews"],
            shelves=["Study"],
        ),
        "yid_1950": _record(
            "Bukh two",
            language="yid",
            date_of_publication=1950,
            subjects=["Jews", "Yiddish poetry"],
        ),
        "heb_1990": _record(
            "Sefer three",
            language="heb",
            date_of_publication=1994,
            shelves=["Office"],
        ),
        "eng_950": _record(
            "Manuscript four",
            language="eng",
            date_of_publication=950,
            subjects=["Manuscripts"],
        ),
        "undated": _record("Undated five", language="eng"),
    }


class TestMatching:
    def test_nothing_typed_matches_every_record(self, catalog):
        found = results.find(_selection())
        assert found.count == len(catalog)

    def test_words_narrow_to_the_matching_records(self, catalog):
        found = results.find(_selection(q="Sefer"))
        assert sorted(_titles(found)) == ["Sefer one", "Sefer three"]

    def test_a_query_with_no_word_matches_nothing(self, catalog):
        found = results.find(_selection(q="!!"))
        assert found.count == 0

    def test_every_match_is_counted_and_reachable(self, db):
        """A search is not cut off at any number of matches."""
        ensure_fts_table()
        Record.objects.bulk_create(
            Record(record_id=f"many-{i}", title=f"Torah volume {i}")
            for i in range(510)
        )
        reindex_all()

        found = results.find(_selection(q="Torah"))
        assert found.count == 510

        last = results.find(_selection(q="Torah", page="21"))
        assert last.page.number == 21
        assert len(last.rows) == 10


class TestFilters:
    def test_a_chosen_value_narrows_the_results(self, catalog):
        found = results.find(_selection(language="heb"))
        assert sorted(_titles(found)) == ["Sefer one", "Sefer three"]

    def test_values_in_one_facet_widen_the_set(self, catalog):
        found = results.find(_selection(language=["heb", "yid"]))
        assert found.count == 3

    def test_values_in_different_facets_narrow_it(self, catalog):
        found = results.find(_selection(language="heb", decade="1950"))
        assert _titles(found) == ["Sefer one"]

    def test_a_facet_keeps_its_other_values_counted(self, catalog):
        """Choosing Hebrew leaves Yiddish counted, so it can be added."""
        found = results.find(_selection(language="heb"))
        languages = _facet(found, "language")
        assert languages["Hebrew"].count == 2
        assert languages["Hebrew"].selected
        assert languages["Yiddish"].count == 1
        assert not languages["Yiddish"].selected

    def test_other_facets_count_only_the_chosen_records(self, catalog):
        found = results.find(_selection(language="heb"))
        assert {
            label: value.count
            for label, value in _facet(found, "decade").items()
        } == {"1990s": 1, "1950s": 1}

    def test_languages_show_by_name(self, catalog):
        found = results.find(_selection())
        assert set(_facet(found, "language")) == {
            "Hebrew",
            "Yiddish",
            "English",
        }

    def test_decades_run_newest_first_by_number(self, catalog):
        """A year before 1000 is a real date, and its decade sorts as a
        number would, after the later ones."""
        found = results.find(_selection())
        decades = next(f for f in found.facets if f.key == "decade")
        labels = [value.label for value in (*decades.shown, *decades.more)]
        assert labels == ["1990s", "1950s", "950s"]

    def test_an_early_decade_filters_its_records(self, catalog):
        found = results.find(_selection(decade="950"))
        assert _titles(found) == ["Manuscript four"]

    def test_subjects_and_shelves_filter(self, catalog):
        jews = Subject.objects.get(heading="Jews")
        found = results.find(_selection(subject=str(jews.pk)))
        assert sorted(_titles(found)) == ["Bukh two", "Sefer one"]

        office = Location.objects.get(label="Office")
        found = results.find(_selection(shelf=str(office.pk)))
        assert _titles(found) == ["Sefer three"]

    def test_bars_measure_against_the_largest_value(self, catalog):
        found = results.find(_selection())
        languages = _facet(found, "language")
        assert languages["Hebrew"].share == 100.0
        assert languages["Yiddish"].share == 50.0

    def test_a_chosen_value_with_no_records_stays_listed(self, catalog):
        """A value chosen, then emptied by another filter, can still be
        taken out again."""
        found = results.find(_selection(language="yid", decade="1990"))
        assert found.count == 0
        yiddish = _facet(found, "language")["Yiddish"]
        assert yiddish.selected
        assert yiddish.count == 0

    def test_unreadable_filter_values_are_ignored(self, catalog):
        found = results.find(_selection(decade="soon", subject="x"))
        assert found.count == len(catalog)


class TestSorting:
    def test_newest_additions_come_first_with_nothing_typed(self, catalog):
        found = results.find(_selection())
        assert found.selection.sort == "added"
        assert _titles(found)[0] == "Undated five"

    def test_a_search_is_ranked_by_relevance(self, catalog):
        assert _selection(q="Sefer").sort == "relevance"

    def test_relevance_needs_words(self, catalog):
        assert _selection(sort="relevance").sort == "added"

    def test_by_year_newest_first_puts_undated_last(self, catalog):
        found = results.find(_selection(sort="year"))
        assert _titles(found)[0] == "Sefer three"
        assert _titles(found)[-1] == "Undated five"

    def test_by_year_oldest_first(self, catalog):
        found = results.find(_selection(sort="year-asc"))
        assert _titles(found)[0] == "Manuscript four"
        assert _titles(found)[-1] == "Undated five"


class TestAddresses:
    def test_defaults_are_left_out(self):
        assert _selection().url() == "/"
        assert _selection("/search/", q="x", sort="relevance").url() == (
            "/search/?q=x"
        )

    def test_toggling_adds_and_removes_a_value(self):
        selection = _selection(q="x")
        assert selection.toggle_url("language", "heb") == (
            "/?q=x&language=heb"
        )
        chosen = _selection(q="x", language="heb")
        assert chosen.toggle_url("language", "heb") == "/?q=x"

    def test_a_change_starts_again_at_the_first_page(self):
        selection = _selection(q="x", page="3", selected="otzar-1")
        assert selection.url(sort="year") == "/?q=x&sort=year"

    def test_clearing_keeps_the_words_and_the_order(self):
        selection = _selection(q="x", language="heb", sort="year")
        assert selection.clear_url() == "/?q=x&sort=year"


@pytest.mark.django_db
class TestPreview:
    def test_the_preview_shows_where_the_record_came_from(self, catalog):
        record = catalog["heb_1950"]
        record.source_catalog = "NLI"
        record.save()

        response = Client().get(f"/search/preview/{record.record_id}/")
        content = response.content.decode()
        assert response.status_code == 200
        assert "Sefer one" in content
        assert "Record from" in content
        assert "National Library of Israel" in content
        assert "Study" in content

    def test_an_unknown_record_is_not_found(self, catalog):
        response = Client().get("/search/preview/no-such-record/")
        assert response.status_code == 404

    def test_the_page_previews_the_first_result(self, catalog):
        response = Client().get("/")
        assert 'aria-labelledby="preview-title"' in response.content.decode()

    def test_the_page_previews_the_record_picked(self, catalog):
        picked = catalog["eng_950"]
        response = Client().get(f"/?selected={picked.record_id}")
        content = response.content.decode()
        preview = content[content.index('id="preview"') :]
        assert "Manuscript four" in preview


@pytest.mark.parametrize(
    "people, line",
    [
        (5, "A; B; C; D; E"),
        (6, "A; B; C; and 3 more"),
    ],
)
def test_a_result_counts_the_names_past_the_first_few(db, people, line):
    ensure_fts_table()
    record = _record("Archive")
    for name in "ABCDEF"[:people]:
        record.add_contributor(Author.objects.create(name=name))
    (row,) = results.find(_selection()).rows
    assert row.byline == [line]


def test_a_result_names_people_and_publishers_in_the_records_order(db):
    ensure_fts_table()
    record = _record("Sefer", place_of_publication="Yerushalayim")
    for name in ("Zunz, Leopold", "American Academy for Jewish Research"):
        record.add_contributor(Author.objects.create(name=name))
    for name in ("Mosad Byaliḳ", "Magnes"):
        record.publishers.add(Publisher.objects.create(name=name))
    (row,) = results.find(_selection()).rows
    assert row.byline == [
        "Zunz, Leopold; American Academy for Jewish Research",
        "Yerushalayim : Mosad Byaliḳ, Magnes",
    ]


class TestNumbersThatCannotBeAnId:
    """SQLite refuses to compare a number past 64 bits."""

    @pytest.mark.parametrize(
        "key",
        ["author", "publisher", "series", "decade", "subject", "shelf"],
    )
    @pytest.mark.parametrize("value", [2**63 - 1, 2**63, -(2**63) - 1, 10**30])
    def test_one_too_large_is_passed_over(self, client, catalog, key, value):
        response = client.get("/", {key: value})
        assert response.status_code == 200
        assert response.context["results"].count == len(catalog)

    def test_the_rest_still_filter(self, client, catalog):
        author = Author.objects.create(name="Peretz, I. L.")
        catalog["yid_1950"].authors.add(author)
        response = client.get("/", {"author": [author.pk, 10**30]})
        assert _titles(response.context["results"]) == ["Bukh two"]


class TestBlankLanguages:
    def test_blanks_are_no_language(self, client, catalog):
        _record("Six", language="   ")
        response = client.get("/")
        found = response.context["results"]
        assert found.count == len(catalog) + 1
        assert "" not in _facet(found, "language")
        assert response.context["totals"]["languages"] == 3

    def test_the_record_page_gives_none(self, client, db):
        record = Record.objects.create(title="Six", language="   ")
        page = client.get(f"/catalog/{record.record_id}/{record.slug}/")
        assert page.context["description"] == []
