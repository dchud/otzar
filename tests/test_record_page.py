"""What a record's page gathers: the card's paragraph, the people, the
numbers, the related records, and the way back to the list."""

import pytest
from django.test import RequestFactory
from django.utils.html import strip_tags

from catalog import record_page, results
from catalog.models import (
    Author,
    ExternalIdentifier,
    Publisher,
    Record,
    Series,
    SeriesVolume,
    Subject,
)
from catalog.search import ensure_fts_table, index_record

HEBREW_AUTHOR = "צפתמן, שרה"


def _url(record, **params):
    query = "&".join(f"{key}={value}" for key, value in params.items())
    path = f"/catalog/{record.record_id}/{record.slug or '-'}/"
    return f"{path}?{query}" if query else path


def _text(client, record):
    """The page's card as a reader meets it, its spaces evened out."""
    content = client.get(_url(record)).content.decode()
    card = content[content.index("<article") : content.index("</article>")]
    return " ".join(strip_tags(card).split())


def _record(title="Sefer", **fields):
    publishers = fields.pop("publishers", ())
    record = Record.objects.create(title=title, **fields)
    for name in publishers:
        record.publishers.add(Publisher.objects.get_or_create(name=name)[0])
    return record


@pytest.mark.django_db
class TestDescription:
    def test_runs_on_in_card_order(self, client):
        record = _record(
            edition="Rev. ed.",
            place_of_publication="Boston",
            publishers=["Beacon Press"],
            date_of_publication=1994,
            physical_description="xv, 323 pages ; 24 cm",
            language="heb",
        )
        record.series.add(Series.objects.create(title="Studia Judaica"))
        assert (
            "Rev. ed. — Boston : Beacon Press, 1994. — "
            "xv, 323 pages ; 24 cm. — (Studia Judaica) — In Hebrew."
        ) in _text(client, record).replace("( ", "(")

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({"place_of_publication": "Boston"}, "Boston."),
            ({"publishers": ["Beacon Press"]}, "Beacon Press."),
            ({"date_of_publication": 1994}, "1994."),
            (
                {"publishers": ["Beacon Press"], "date_of_publication": 950},
                "Beacon Press, 950.",
            ),
        ],
    )
    def test_a_missing_part_leaves_no_punctuation_behind(
        self, client, fields, expected
    ):
        assert f"Published {expected}" in _text(client, _record(**fields))

    def test_a_record_with_nothing_to_describe_has_no_paragraph(self, client):
        assert "Published" not in _text(client, _record())

    def test_each_edition_statement_is_its_own(self, client):
        record = _record(edition="The Schottenstein edition.\nFirst edition.")
        assert "The Schottenstein edition. — First edition." in _text(
            client, record
        )

    def test_the_publishers_own_place_stands_in_for_a_missing_one(self, db):
        record = _record()
        record.publishers.add(
            Publisher.objects.create(name="Beacon Press", place="Boston")
        )
        assert record_page.imprint(record).place == "Boston"

    @pytest.mark.parametrize(
        ("printed", "precision", "year"),
        [
            ("776=2015", Record.YEAR, ""),
            ("תשע״ו", Record.YEAR, "2015"),
            ("", Record.YEAR, ""),
            ("[201-?]", Record.DECADE, "2010s"),
        ],
    )
    def test_the_year_follows_a_date_that_leaves_it_out(
        self, db, printed, precision, year
    ):
        record = _record(
            date_of_publication=2015,
            date_of_publication_display=printed,
            date_of_publication_precision=precision,
        )
        assert record_page.imprint(record).year == year

    @pytest.mark.parametrize(
        ("statement", "place", "published"),
        [
            (
                "[S.l. : s.n.], 1980",
                "",
                "Published [S.l. : s.n.], 1980 96 p.",
            ),
            (
                "[London : s.n.], 1980",
                "[London]",
                "Published [London : s.n.], 1980 96 p.",
            ),
            (
                "בערלין : [חמו״ל], 1980",
                "Berlin",
                "Published בערלין : [חמו״ל], 1980 Berlin, 1980. — 96 p.",
            ),
        ],
        ids=["nothing more", "its own brackets", "another script"],
    )
    def test_the_statement_as_printed_is_not_repeated(
        self, client, statement, place, published
    ):
        record = _record(
            publication_statement=statement,
            place_of_publication=place,
            date_of_publication=1980,
            date_of_publication_display="1980",
            physical_description="96 p.",
        )
        assert published in _text(client, record)

    @pytest.mark.parametrize(
        ("code", "note"),
        [
            ("heb", "In Hebrew"),
            ("mul", "In several languages"),
            ("und", ""),
            ("zxx", ""),
            ("", ""),
        ],
    )
    def test_the_language_reads_as_a_note(self, code, note):
        assert record_page.language_note(code) == note


@pytest.mark.django_db
class TestPeople:
    def test_those_with_the_same_role_are_taken_together(self, client):
        record = _record()
        for name, roles in (
            ("Heil, Johannes", ["edt"]),
            ("Lieb, Ludger", ["edt"]),
            ("Gold, Avie", ["trl"]),
        ):
            record.add_contributor(Author.objects.create(name=name), roles)
        assert (
            "Heil, Johannes; Lieb, Ludger (editors); Gold, Avie (translator)"
        ) in _text(client, record)

    def test_a_role_of_several_words_is_left_as_it_is(self, db):
        record = _record()
        for name in ("One", "Two"):
            record.add_contributor(Author.objects.create(name=name), ["aui"])
        (group,) = record_page.people(record)
        assert group.role == "author of introduction, etc."

    def test_authors_alone_need_no_role(self, client):
        record = _record()
        record.add_contributor(
            Author.objects.create(
                name=HEBREW_AUTHOR, name_romanized="Zfatman, Sara"
            ),
            ["aut"],
        )
        text = _text(client, record)
        assert f"{HEBREW_AUTHOR} / Zfatman, Sara" in text
        assert "(author)" not in text

    def test_an_author_beside_someone_else_is_named_as_one(self, client):
        record = _record()
        record.add_contributor(Author.objects.create(name="One"), ["aut"])
        record.add_contributor(Author.objects.create(name="Two"), ["ill"])
        assert "One (author); Two (illustrator)" in _text(client, record)


@pytest.mark.django_db
class TestSets:
    @pytest.fixture
    def volume(self, db):
        series = Series.objects.create(
            title="Talmud Bavli", kind=Series.KIND_WORK
        )
        records = [_record(f"Volume {n}") for n in (1, 2)]
        for number, record in zip(("1", "2"), records, strict=True):
            SeriesVolume.objects.create(
                series=series, record=record, volume_number=number
            )
        SeriesVolume.objects.create(
            series=series, volume_number="3", held=False
        )
        return records[1]

    def test_the_place_in_the_set_is_in_the_series_statement(
        self, client, volume
    ):
        assert "(Talmud Bavli ; 2)" in _text(client, volume)

    def test_the_other_volumes_are_set_out(self, client, volume):
        text = _text(client, volume)
        assert "Volumes 1 2 3 not held" in text

    def test_a_volume_with_a_record_and_no_copy_is_not_held(
        self, client, volume
    ):
        SeriesVolume.objects.filter(record=volume).update(held=False)
        first = Record.objects.get(title="Volume 1")
        assert "Volumes 1 2 not held 3 not held" in _text(client, first)
        assert "Volumes 1 2 not held 3 not held" in _text(client, volume)

    def test_the_volumes_without_a_number_are_counted(self, client, volume):
        series = Series.objects.get()
        unnumbered = _record("Index")
        unnumbered.series.add(series)
        _record("Glossary").series.add(series)
        for record in (volume, unnumbered):
            assert "3 not held 2 more without a number" in _text(
                client, record
            )

    def test_a_set_of_one_without_a_number_has_no_volumes_to_set_out(
        self, client
    ):
        record = _record()
        record.series.add(
            Series.objects.create(title="Shas", kind=Series.KIND_WORK)
        )
        text = _text(client, record)
        assert "(Shas)" in text
        assert "Volumes" not in text

    def test_a_set_is_named_once_when_the_record_is_in_both_ways(
        self, client, volume
    ):
        volume.series.add(Series.objects.get())
        assert _text(client, volume).count("(Talmud Bavli") == 1


@pytest.mark.django_db
class TestIdentifiers:
    def _add(self, record, kind, *values):
        for value in values:
            ExternalIdentifier.objects.create(
                record=record, identifier_type=kind, value=value
            )

    def _values(self, numbers):
        return [number.value for number in numbers]

    def test_come_in_one_order_with_the_longer_isbn_first(self, db):
        record = _record()
        self._add(record, "OCLC", "930787792")
        self._add(record, "ISBN", "9654938049", "9789654938044")
        self._add(record, "LCC", "BM729.D92 Z43 2015")
        numbers = record_page.identifiers(record)
        assert [n.label for n in numbers] == ["Call number", "ISBN", "OCLC"]
        assert self._values(numbers[1].shown) == [
            "9789654938044",
            "9654938049",
        ]

    @pytest.mark.parametrize(
        ("count", "shown", "folded"), [(5, 5, 0), (6, 3, 3), (38, 3, 35)]
    )
    def test_a_long_run_is_folded(self, db, count, shown, folded):
        record = _record()
        self._add(record, "ISBN", *(f"97814226{n:05}" for n in range(count)))
        (isbns,) = record_page.identifiers(record)
        assert len(isbns.shown) == shown
        assert len(isbns.folded) == folded

    def test_an_lccn_links_to_the_library_of_congress(self, client):
        record = _record()
        self._add(record, "LCCN", "2016403664")
        content = client.get(_url(record)).content.decode()
        assert 'href="https://lccn.loc.gov/2016403664"' in content


@pytest.mark.django_db
class TestLongText:
    def test_a_long_text_is_folded_and_a_short_one_is_not(self):
        assert not record_page.is_long("Includes an index.")
        assert record_page.is_long("x" * 701)
        assert record_page.is_long("a line\n" * 11)


@pytest.mark.django_db
class TestSourceRecord:
    def test_says_where_the_record_came_from(self, client):
        record = _record(
            source_catalog="LC",
            source_marc={
                "fields": [
                    {"001": "123"},
                    {
                        "245": {
                            "ind1": "1",
                            "ind2": "0",
                            "subfields": [{"a": "Sefer"}],
                        }
                    },
                ]
            },
        )
        assert "Record from the Library of Congress · MARC, 2 fields" in _text(
            client, record
        )
        assert record_page.marc_fields(record.source_marc) == [
            {
                "tag": "001",
                "indicators": "  ",
                "subfields": [{"code": "", "value": "123"}],
            },
            {
                "tag": "245",
                "indicators": "10",
                "subfields": [{"code": "a", "value": "Sefer"}],
            },
        ]

    def test_a_record_kept_without_its_marc_still_says_so(self, client):
        record = _record(source_catalog="NLI")
        assert "Record from the National Library of Israel" in _text(
            client, record
        )


@pytest.mark.django_db
class TestRelated:
    def test_lists_a_few_and_links_to_the_rest(self, client):
        author = Author.objects.create(name="Brown, John Seely")
        records = [_record(f"Work {n}") for n in range(5)]
        for record in records:
            record.authors.add(author)
        related = record_page.same_people(records[0])
        assert (related.how, related.what) == ("by", "Brown, John Seely")
        assert related.has_more
        assert len(related.records) == record_page.SAME_PEOPLE_SHOWN
        assert records[0] not in related.records

        # The link counts what it opens, which has this record in it.
        found = client.get(related.all_url).context["results"]
        assert found.count == related.total == 5
        text = strip_tags(client.get(_url(records[0])).content.decode())
        assert "All 5 by Brown, John Seely" in text

    def test_several_people_are_not_named(self, db):
        record, other = _record("One"), _record("Two")
        for name in ("Brown", "Duguid"):
            author = Author.objects.create(name=name)
            record.authors.add(author)
            other.authors.add(author)
        related = record_page.same_people(record)
        assert related.what == "the same people"
        # Sharing both people does not count a book twice, and with
        # every one of them listed there is nothing to link to.
        assert related.total == 2
        assert not related.has_more

    def test_those_sharing_most_subjects_come_first(self, client):
        both, one, record = _record("Both"), _record("One"), _record("This")
        for heading, records in (
            ("Jewish philosophy", (both, one, record)),
            ("Medieval philosophy", (both, record)),
        ):
            subject = Subject.objects.create(heading=heading)
            for each in records:
                each.subjects.add(subject)
        related = record_page.same_subjects(record)
        assert related.records == [both, one]
        assert related.what == "the same subjects"
        assert client.get(related.all_url).context["results"].count == 3

    def test_a_record_with_no_relations_leaves_the_section_out(self, client):
        record = _record()
        record.subjects.add(Subject.objects.create(heading="Alone"))
        assert record_page.same_people(record) is None
        assert record_page.same_subjects(record) is None
        content = client.get(_url(record)).content.decode()
        assert "In the catalog" not in content


@pytest.mark.django_db
class TestPlaceInTheList:
    @pytest.fixture
    def found(self, db):
        """Thirty records on one subject, over two pages of results."""
        ensure_fts_table()
        records = [
            _record(f"Midrash {n}", date_of_publication=1900 + n)
            for n in range(30)
        ]
        for record in records:
            index_record(record)
        return records

    def _place(self, client, record, **params):
        return client.get(_url(record, **params)).context["place"]

    def test_there_is_none_without_a_list(self, client, found):
        assert self._place(client, found[0]) is None
        assert self._place(client, found[0], q="midrash") is None

    def test_says_which_one_this_is(self, client, found):
        params = {"from": "search", "q": "midrash", "sort": "year-asc"}
        place = self._place(client, found[0], **params)
        assert (place.position, place.total) == (1, 30)
        assert place.previous_url == ""
        assert place.next_url.startswith(_url(found[1]))
        assert "sort=year-asc" in place.next_url

        last = self._place(client, found[-1], **params)
        assert (last.position, last.next_url) == (30, "")

    def test_goes_back_to_the_page_the_record_is_on(self, client, found):
        record = found[27]
        place = self._place(
            client, record, **{"from": "search", "sort": "year-asc"}
        )
        assert place.back_url.endswith(f"#{record.record_id}")
        page = client.get(place.back_url)
        assert record in [row.record for row in page.context["results"].rows]
        assert page.context["preview"] == record

    def test_next_follows_the_order_of_the_results(self, client, found):
        rows = client.get("/search/?q=midrash").context["results"].rows
        place = client.get(rows[3].url).context["place"]
        assert place.position == 4
        assert place.next_url == rows[4].url
        assert place.previous_url == rows[2].url

    @pytest.mark.parametrize("sort", ["relevance", "year", "added"])
    def test_next_goes_on_into_the_other_spellings(self, client, db, sort):
        ensure_fts_table()
        for title, year in (("Ḥayim", 2020), ("Chaim", 1950), ("Haim", 1990)):
            index_record(_record(title, date_of_publication=year))
        rows = (
            client.get("/search/", {"q": "Chaim", "sort": sort})
            .context["results"]
            .rows
        )
        assert rows[0].record.title == "Chaim"
        for at, row in enumerate(rows):
            place = client.get(row.url).context["place"]
            assert (place.position, place.total) == (at + 1, 3)
            assert place.next_url == (rows[at + 1].url if at < 2 else "")
            assert place.previous_url == (rows[at - 1].url if at else "")

    def test_a_record_no_longer_in_the_list_keeps_the_way_back(
        self, client, found
    ):
        stray = _record("Zohar")
        index_record(stray)
        place = self._place(
            client, stray, **{"from": "search", "q": "midrash"}
        )
        assert (place.position, place.total) == (None, 30)
        assert place.back_url == "/search/?q=midrash"
        assert (place.previous_url, place.next_url) == ("", "")

    def test_the_search_box_keeps_the_words(self, client, found):
        response = client.get(
            _url(found[0], **{"from": "search", "q": "midrash"})
        )
        assert response.context["search_query"] == "midrash"


@pytest.mark.django_db
class TestNarrowingByAuthor:
    def test_an_author_narrows_the_list_and_can_be_taken_out(self, client):
        ensure_fts_table()
        author = Author.objects.create(name="Brown, John Seely")
        mine, other = _record("Mine", language="eng"), _record("Other")
        mine.authors.add(author)
        selection = results.Selection.from_request(
            RequestFactory().get("/", {"author": author.pk})
        )
        found = results.find(selection)
        assert [row.record for row in found.rows] == [mine]
        # A filter to take out, and not a facet of its own.
        ((label, value),) = found.chosen
        assert (label, value.label) == ("Author", "Brown, John Seely")
        assert value.url == "/"
        assert "author" not in [facet.key for facet in found.facets]
        # The other filters count only that author's records.
        language = next(f for f in found.facets if f.key == "language")
        assert [v.count for v in language.shown] == [1]
        assert selection.filtered
        assert selection.clear_url() == "/"
        assert other not in [row.record for row in found.rows]
