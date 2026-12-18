"""A record's edition, description, summary, notes, publication statement
and roles: read from MARC, stored on import, and filled on the records
that were imported without them.
"""

import importlib
import json
from xml.sax.saxutils import escape

import mrrc
import pytest
from django.apps import apps
from django.contrib.auth.models import User
from django.urls import reverse

from catalog.models import Author, Record
from catalog.search import ensure_fts_table, search
from ingest.views import _create_record_from_candidate
from sources.marc import (
    parse_record,
    record_from_marcjson,
    record_to_marcjson,
)

_migration = importlib.import_module(
    "catalog.migrations.0015_description_and_roles"
)

TITLE = ("245", "$aSefer ha-Kuzari")


def _marc(*fields):
    """A MARC record of (tag, "$a..$b..") data fields."""
    datafields = "".join(
        f'<datafield tag="{tag}" ind1=" " ind2=" ">'
        + "".join(
            f'<subfield code="{part[0]}">{escape(part[1:])}</subfield>'
            for part in content.split("$")[1:]
        )
        + "</datafield>"
        for tag, content in fields
    )
    return mrrc.xml_to_record(
        '<record xmlns="http://www.loc.gov/MARC21/slim">'
        "<leader>00000nam a2200000 i 4500</leader>"
        f"{datafields}</record>"
    )


def _parsed(*fields):
    return parse_record(_marc(TITLE, *fields))


class TestPublicationStatement:
    ROMANIZED = ("264", "$6880-02$aYerushalayim :$bMosad Byaliḳ,$c1972.")

    def test_is_the_880_of_a_romanized_one(self):
        parsed = _parsed(
            self.ROMANIZED,
            ("880", "$6264-02/(2/r$aירושלים :$bמוסד ביאליק,$c1972."),
        )
        assert parsed["publication_statement"] == (
            "ירושלים : מוסד ביאליק, 1972."
        )
        assert parsed["place"] == "Yerushalayim :"

    def test_punctuation_the_catalog_left_out_is_supplied(self):
        parsed = _parsed(
            self.ROMANIZED,
            ("880", "$6264-02/(2/r$aירושלים$aתל אביב$bמוסד ביאליק$c1972"),
        )
        assert parsed["publication_statement"] == (
            "ירושלים ; תל אביב : מוסד ביאליק, 1972"
        )

    def test_direction_marks_beside_punctuation_are_dropped(self):
        parsed = _parsed(
            self.ROMANIZED,
            (
                "880",
                "$6264-02$a\u200fירושלים :\u200f$b\u200fכרמל,\u200f$c1972",
            ),
        )
        assert parsed["publication_statement"] == "ירושלים : כרמל, 1972"

    @pytest.mark.parametrize(
        "fields",
        [
            [("264", "$aירושלים :$bכרמל,$c1972")],
            [("264", "$aNew York :$bKtav,$c1972")],
            [
                ("264", "$6880-02$aירושלים :$bכרמל,$c1972"),
                ("880", "$6264-02$aYerushalayim :$bKarmel,$c1972"),
            ],
        ],
        ids=["hebrew alone", "english alone", "romanized in the 880"],
    )
    def test_is_absent_where_the_place_and_publisher_already_say_it(
        self, fields
    ):
        assert _parsed(*fields)["publication_statement"] is None


class TestEditionAndDescription:
    def test_each_edition_statement_is_kept(self):
        parsed = _parsed(
            ("250", "$aThe Schottenstein edition."),
            ("250", "$aFirst edition."),
        )
        assert parsed["edition"] == [
            "The Schottenstein edition.",
            "First edition.",
        ]

    def test_an_edition_is_in_the_script_of_the_item(self):
        parsed = _parsed(
            ("250", "$6880-01$aMahadurah rishonah."),
            ("880", "$6250-01$aמהדורה ראשונה."),
        )
        assert parsed["edition"] == ["מהדורה ראשונה."]

    def test_the_description_is_one_statement(self):
        parsed = _parsed(("300", "$a15, 581 pages :$bmap ;$c25 cm +$e1 disc"))
        assert parsed["physical_description"] == [
            "15, 581 pages : map ; 25 cm + 1 disc"
        ]


class TestNotes:
    def test_notes_about_the_edition_are_kept_in_order(self):
        parsed = _parsed(
            ("504", "$aIncludes bibliographical references."),
            ("500", "$aTranslated from the Yiddish."),
            ("546", "$aText in Hebrew;$bHebrew alphabet."),
        )
        assert parsed["catalog_notes"] == [
            "Includes bibliographical references.",
            "Translated from the Yiddish.",
            "Text in Hebrew; Hebrew alphabet.",
        ]

    @pytest.mark.parametrize(
        "field",
        [
            ("541", "$aDonor 325"),
            ("561", "$aFrom the estate of Cantor Binyamin Glickman."),
            ("583", "$aReplace;"),
            ("588", "$aDescription based on print version."),
            ("590", "$aNo. 9 only."),
            ("500", "$aLibrary's copy lacks the cover.$5DLC"),
        ],
    )
    def test_notes_about_a_librarys_own_copy_or_record_are_not(self, field):
        assert _parsed(field)["catalog_notes"] == []

    def test_links_and_identifiers_are_not_part_of_a_note(self):
        parsed = _parsed(
            ("500", "$3v. 1$aHebrew and English.$9heb$uhttp://example.org")
        )
        assert parsed["catalog_notes"] == ["v. 1 Hebrew and English."]

    def test_an_880_with_no_counterpart_is_a_note_of_its_own(self):
        parsed = _parsed(
            ("500", "$aIncludes index."), ("880", "$6500-00$aכולל מפתח.")
        )
        assert parsed["catalog_notes"] == ["Includes index.", "כולל מפתח."]

    def test_the_summary_is_apart_from_the_notes(self):
        parsed = _parsed(("520", "$aA philosophical dialogue."))
        assert parsed["summary"] == ["A philosophical dialogue."]
        assert parsed["catalog_notes"] == []


class TestNames:
    def test_each_name_has_its_roles(self):
        parsed = _parsed(
            ("100", "$aHalevi, Judah,$eauthor."),
            ("700", "$aSlonimsky, Henry,$ewriter of introduction."),
            ("700", "$aHirschfeld, Hartwig,$4trl$4edt"),
            ("700", "$aBaneth, D. H."),
        )
        assert parsed["author_roles"] == ["aut"]
        assert parsed["additional_authors"] == [
            {"name": "Slonimsky, Henry,", "roles": ["win"]},
            {"name": "Hirschfeld, Hartwig,", "roles": ["trl", "edt"]},
            {"name": "Baneth, D. H.", "roles": []},
        ]

    def test_a_name_given_twice_has_both_roles(self):
        parsed = _parsed(
            ("700", "$aPick, S.,$eeditor."), ("700", "$aPick, S.,$eauthor.")
        )
        assert parsed["additional_authors"] == [
            {"name": "Pick, S.,", "roles": ["edt", "aut"]}
        ]

    @pytest.mark.parametrize(
        "role", ["current owner", "former owner", "בעלים נוכחיים"]
    )
    def test_an_owner_of_a_copy_is_not_one_of_the_names(self, role):
        assert (
            _parsed(("700", f"$aGross, William L.,$e{role}"))[
                "additional_authors"
            ]
            == []
        )

    def test_an_owner_who_did_something_else_is(self):
        parsed = _parsed(("700", "$aGross, W.,$eeditor,$ecurrent owner"))
        assert parsed["additional_authors"] == [
            {"name": "Gross, W.,", "roles": ["edt"]}
        ]


def test_the_stored_marc_reads_back_as_the_same_record():
    marc = _marc(TITLE, ("500", "$aכולל מפתח."), ("500", "$aIndex."))
    stored = record_to_marcjson(marc)
    assert record_to_marcjson(record_from_marcjson(stored)) == stored


FIELDS = (
    TITLE,
    ("100", "$aHalevi, Judah,$eauthor."),
    ("250", "$aRev. ed."),
    ("264", "$6880-02$aYerushalayim :$bMosad Byaliḳ,$c1972."),
    ("300", "$axv, 322 p."),
    ("500", "$aTranslated from the Arabic."),
    ("504", "$aIncludes an index."),
    ("520", "$aA philosophical dialogue."),
    ("700", "$aHirschfeld, Hartwig,$etranslator."),
    ("700", "$aGross, William L.,$ecurrent owner"),
    ("880", "$6264-02/(2/r$aירושלים :$bמוסד ביאליק,$c1972."),
)


def _roles(record):
    return {c.author.name: c.roles for c in record.contributions.all()}


@pytest.mark.django_db
class TestImport:
    @pytest.fixture
    def record(self, monkeypatch):
        monkeypatch.setattr("ingest.views.fetch_cover", lambda record: None)
        return _create_record_from_candidate(
            parse_record(_marc(*FIELDS)), user=None, notes="Gift of a friend"
        )

    def test_the_description_is_stored(self, record):
        assert record.edition == "Rev. ed."
        assert record.physical_description == "xv, 322 p."
        assert record.summary == "A philosophical dialogue."
        assert record.publication_statement == "ירושלים : מוסד ביאליק, 1972"
        assert record.catalog_notes == (
            "Translated from the Arabic.\nIncludes an index."
        )

    def test_the_catalogers_own_notes_stay_apart(self, record):
        assert record.notes == "Gift of a friend"

    def test_each_person_has_their_role(self, record):
        assert _roles(record) == {
            "Halevi, Judah": ["aut"],
            "Hirschfeld, Hartwig": ["trl"],
        }

    def test_a_publisher_is_found_in_either_script(self, record):
        for words in ("מוסד ביאליק", "Byaliḳ"):
            assert [hit[0] for hit in search(words)] == [record.record_id]


@pytest.mark.django_db
class TestReadingStoredMarcAgain:
    """The migration that fills the fields on records already here."""

    def _read_again(self, *names, **values):
        record = Record.objects.create(
            title="Sefer ha-Kuzari",
            source_marc=record_to_marcjson(_marc(*FIELDS)),
            **values,
        )
        for name in names:
            author, _ = Author.objects.get_or_create(name=name)
            record.authors.add(author)
        _migration.read_source_marc(apps, None)
        record.refresh_from_db()
        return record

    def test_gives_what_an_import_gives(self, monkeypatch):
        monkeypatch.setattr("ingest.views.fetch_cover", lambda record: None)
        fresh = _create_record_from_candidate(
            parse_record(_marc(*FIELDS)), user=None
        )
        record = self._read_again("Halevi, Judah", "Hirschfeld, Hartwig")
        for field in _migration.TEXT_FIELDS:
            assert getattr(record, field) == getattr(fresh, field), field
        assert _roles(record) == _roles(fresh)

    def test_finds_an_author_filed_under_another_form_of_the_name(self):
        author = Author.objects.create(
            name="יהודה הלוי", variant_names=["Halevi, Judah"]
        )
        record = self._read_again(author.name)
        assert _roles(record) == {author.name: ["aut"]}

    def test_an_owner_is_taken_off_the_record_and_out_of_the_catalog(self):
        record = self._read_again("Halevi, Judah", "Gross, William L.")
        assert _roles(record) == {"Halevi, Judah": ["aut"]}
        assert not Author.objects.filter(name__startswith="Gross").exists()

    def test_an_owner_who_wrote_another_book_stays_in_the_catalog(self):
        other = Record.objects.create(title="Catalog of Catalogs")
        other.authors.add(Author.objects.create(name="Gross, William L."))
        record = self._read_again("Gross, William L.")
        assert _roles(record) == {}
        assert _roles(other) == {"Gross, William L.": []}

    def test_a_record_with_no_source_marc_is_left_alone(self):
        record = Record.objects.create(title="Typed in", edition="2nd")
        self._read_again()
        record.refresh_from_db()
        assert record.edition == "2nd"


@pytest.mark.django_db
class TestForm:
    def test_a_record_can_be_entered_with_all_of_them(self, client):
        ensure_fts_table()
        client.force_login(User.objects.create_user("cataloger"))
        response = client.post(
            reverse("manual_entry"),
            {
                "title": "Sefer ha-Kuzari",
                "people": json.dumps(
                    [
                        {
                            "label": "Hirschfeld, Hartwig",
                            "roles": [{"value": "trl"}, {"value": "edt"}],
                        }
                    ]
                ),
                "edition": "Rev. ed.",
                "physical_description": "xv, 322 p.",
                "summary": "A philosophical dialogue.",
                "catalog_notes": "Includes an index.",
                "publication_statement": "ירושלים : מוסד ביאליק, 1972",
            },
        )
        assert response.status_code == 302
        record = Record.objects.get()
        assert record.edition == "Rev. ed."
        assert record.physical_description == "xv, 322 p."
        assert record.summary == "A philosophical dialogue."
        assert record.catalog_notes == "Includes an index."
        assert record.publication_statement == "ירושלים : מוסד ביאליק, 1972"
        assert _roles(record) == {"Hirschfeld, Hartwig": ["trl", "edt"]}
