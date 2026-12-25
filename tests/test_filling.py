"""Filling what a record leaves out from other catalogs' records, and
saying which catalog each detail came from."""

import json

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils.html import strip_tags

from catalog.models import Author, OtherSource, Record, Subject
from catalog.search import ensure_fts_table
from ingest.candidates import already_here, candidate_key
from ingest.cards import lay_out
from ingest.filling import Filled
from ingest.forms import RecordForm
from ingest.views import _create_record_from_candidate
from sources.marc import parse_record
from tests.candidates import marc_record, named, published_by
from tests.scans import confirm_url, scan_with

pytestmark = pytest.mark.django_db

ISBN = "9789653010611"


@pytest.fixture(autouse=True)
def search_index(db):
    ensure_fts_table()


def _record(catalog, **fields):
    return {
        "title": "ספר הכוזרי",
        "isbns": [{"value": ISBN, "qualifier": ""}],
        "source_catalog": catalog,
        **fields,
    }


# As the National Library of Israel often gives a book: in Hebrew alone.
NLI = _record(
    "NLI",
    authors=[named("הלוי, יהודה, 1075-1141.", "", "aut")],
    publishers=[published_by("מוסד הרב קוק", "ירושלים")],
    place="ירושלים",
    date='תשל"ג 1973',
)
# And as the Library of Congress gives it: in both scripts.
LC = _record(
    "LC",
    title_romanized="Sefer ha-Kuzari",
    authors=[named("הלוי, יהודה, 1075-1141", "Judah, ha-Levi, 1075-1141")],
    publishers=[published_by("Mosad ha-Rav Ḳuḳ", "Jerusalem")],
    place="Jerusalem",
    date="1973",
    physical_description=["xx, 300 p. ; 24 cm."],
    subjects=["Judaism -- Works to 1900", "Philosophy, Jewish"],
    lccn="  73950123 ",
    lc_classification="BM550 .J79",
)


def _offer(picked, other):
    card = next(
        card
        for card in lay_out([picked, other]).cards
        if card.key == candidate_key(picked)
    )
    (offer,) = card.offers
    return offer


class TestWhatIsFilled:
    def test_what_the_record_leaves_out(self):
        filled = Filled(NLI, [LC])
        record = filled.record()
        assert record.title_romanized == "Sefer ha-Kuzari"
        assert record.physical_description == "xx, 300 p. ; 24 cm"
        assert filled.giver("subjects") is LC
        assert ("LCCN", "73950123") in filled.numbers

    def test_nothing_it_gives_is_changed(self):
        alone, filled = Filled(NLI).record(), Filled(NLI, [LC])
        record = filled.record()
        for column in (
            "title",
            "place_of_publication",
            "date_of_publication_display",
        ):
            assert getattr(record, column) == getattr(alone, column)
        assert filled.giver("publisher") is NLI

    def test_alone_it_is_the_candidate(self):
        filled = Filled(NLI)
        assert filled.people() == NLI["authors"]
        assert filled.numbers == [("ISBN", ISBN)]

    def test_a_name_is_romanized_by_the_same_name(self):
        (person,) = Filled(NLI, [LC]).people()
        assert person["name_romanized"] == "Judah, ha-Levi, 1075-1141"
        assert person["roles"] == ["aut"]

    def test_a_name_that_cannot_be_paired_is_left(self):
        """Nothing says that the two are one person."""
        other = {**LC, "authors": [named("Judah, ha-Levi, 1075-1141")]}
        adds = Filled(NLI, [other])
        assert [p["name_romanized"] for p in adds.people()] == [""]

    def test_people_and_subjects_are_filled_only_when_there_are_none(self):
        picked = {**NLI, "subjects": ["Kuzari"]}
        other = {**LC, "authors": [*LC["authors"], named("Even-Shemuʼel")]}
        filled = Filled(picked, [other])
        assert filled.giver("subjects") is picked
        assert len(filled.people()) == 1

    def test_a_title_in_latin_letters_has_no_romanized_form(self):
        picked = {**NLI, "title": "The Kuzari"}
        assert Filled(picked, [LC]).record().title_romanized == ""

    def test_the_first_of_two_gives_a_detail(self):
        dnb = _record("DNB", subjects=["Judentum"], edition=["2. Aufl."])
        filled = Filled(NLI, [LC, dnb])
        assert filled.giver("subjects") is LC
        assert filled.giver("edition") is dnb

    def test_a_year_comes_with_how_it_is_printed(self):
        dated = parse_record(
            marc_record(
                ("008", "730101s195u    is            000 0 heb d"),
                ("245", "$aSefer ha-Kuzari"),
                ("260", "$c[195-?]"),
            )
        )
        record = Filled(_record("NLI"), [dated]).record()
        assert record.date_of_publication == 1950
        assert record.date_of_publication_precision == Record.DECADE
        assert record.date_of_publication_display == "[195-?]"


class TestNumbers:
    def _added(self, picked, other):
        (adds,) = Filled(
            _record("NLI", **picked), [_record("LC", **other)]
        ).additions
        return adds.numbers

    def test_one_isbn_in_two_lengths_is_one_number(self):
        short = {"isbns": [{"value": "9653010611", "qualifier": ""}]}
        assert self._added({}, short) == []

    def test_a_further_isbn_is_added(self):
        isbns = [{"value": v, "qualifier": ""} for v in (ISBN, "0812094689")]
        assert self._added({}, {"isbns": isbns}) == [("ISBN", "0812094689")]

    def test_one_call_number_is_enough(self):
        picked = {"lc_classification": "BM550", "dewey_classification": "296"}
        other = {"lc_classification": "B759", "dewey_classification": "181"}
        assert self._added(picked, other) == []
        assert self._added({}, other) == [("LCC", "B759"), ("DDC", "181")]


class TestWhatThePageSays:
    def test_what_one_would_add(self):
        offer = _offer(NLI, LC)
        assert offer.what == (
            "the romanized title, romanized names, page count, subjects, "
            "call number and LCCN"
        )
        assert ("LCCN", "73950123") in offer.values
        assert (
            "subjects",
            "Judaism -- Works to 1900; Philosophy, Jewish",
        ) in offer.values

    def test_the_card_says_the_same_is_missing(self):
        card = lay_out([NLI, LC]).cards[0]
        assert card.missing == _offer(NLI, LC).what.removeprefix("the ")

    def test_more_numbers_of_a_kind_it_has(self):
        def with_isbns(*values):
            isbns = [{"value": v, "qualifier": ""} for v in (ISBN, *values)]
            return _record("LC", isbns=isbns)

        one = _offer(_record("NLI"), with_isbns("0812094689"))
        two = _offer(_record("NLI"), with_isbns("0812094689", "0899060110"))
        assert (one.what, two.what) == ("another ISBN", "more ISBNs")

    def test_another_library_number_alone_is_no_reason(self):
        offer = _offer(_record("NLI", oclc="111"), _record("DNB", oclc="222"))
        assert offer.what == ""

    def test_one_that_adds_nothing(self):
        assert _offer(LC, {**NLI, "authors": LC["authors"]}).what == ""

    def test_what_it_disagrees_on(self):
        assert _offer(NLI, LC).card.differences == ""
        later = {**LC, "date": "1980"}
        assert _offer(NLI, later).card.differences == "year"

    def test_a_long_summary_is_cut_short(self):
        offer = _offer(NLI, {**LC, "summary": ["About the book. " * 40]})
        text = dict(offer.values)["summary"]
        assert len(text) < 170
        assert text.endswith(" …")


def _add(picked, *others):
    return _create_record_from_candidate(picked, None, others=others)


class TestTheRecord:
    def test_it_says_which_catalog_gave_what(self):
        record = _add(NLI, LC)
        assert record.source_line == (
            "the National Library of Israel; romanized title, romanized "
            "names, page count, subjects, call number and LCCN from the "
            "Library of Congress"
        )
        assert {s.source for s in Subject.objects.all()} == {"LC"}

    def test_one_made_from_a_single_record(self):
        record = _add(NLI)
        assert record.source_line == "the National Library of Israel"
        assert not OtherSource.objects.exists()
        assert (record.title_romanized, record.subjects.count()) == ("", 0)

    def test_the_other_record_is_kept_whole(self):
        marc = {"leader": "", "fields": [{"001": "73950123"}]}
        record = _add(NLI, {**LC, "source_marc": marc})
        (source,) = record.other_sources.all()
        assert (source.catalog, source.marc) == ("LC", marc)

    def test_the_book_is_known_by_either_number(self):
        own = {"leader": "", "fields": [{"001": "123456789"}]}
        dnb = {**LC, "source_catalog": "DNB", "source_marc": own}
        record = _add(NLI, dnb)
        again = {"source_catalog": "DNB", "source_marc": own}
        assert already_here([again]) == [[record]]

    def test_a_name_already_here_is_not_credited(self):
        """The person's own romanized form stays, and the other catalog's
        is kept as another name."""
        name = NLI["authors"][0]["name"]
        Author.objects.create(name=name, name_romanized="Yehudah ha-Levi")
        record = _add(NLI, LC)
        assert "romanized names" not in record.source_line
        assert Author.objects.get().name_romanized == "Yehudah ha-Levi"

    def _edit(self, record, **changes):
        shown = RecordForm(instance=record)
        data = {
            name: shown[name].value() or ""
            for name in shown.fields
            if name not in shown.chosen
        }
        data.update(
            {name: json.dumps(items) for name, items in shown.chosen.items()},
            language=record.language,
        )
        form = RecordForm({**data, **changes}, instance=record)
        assert form.is_valid(), form.errors
        form.save()
        return Record.objects.get(pk=record.pk)

    def test_what_a_person_rewrites_is_theirs(self):
        record = self._edit(_add(NLI, LC), title_romanized="Sefer haKuzari")
        assert "romanized title" not in record.source_line
        assert "subjects" in record.source_line

    def test_saving_with_no_change_keeps_the_credit(self):
        record = _add(NLI, LC)
        before = record.source_line
        assert self._edit(record).source_line == before

    def test_subjects_are_credited_while_one_is_left(self):
        record = _add(NLI, LC)
        record.subjects.remove(record.subjects.first())
        assert "subjects" in record.source_line
        record.subjects.clear()
        assert "subjects" not in record.source_line

    def test_two_records_of_one_catalog(self):
        record = _add(_record("NLI"), _record("NLI", edition=["2nd ed."]))
        assert record.source_line == (
            "the National Library of Israel; edition from another of its "
            "records"
        )


@pytest.fixture
def client(client, db):
    client.force_login(User.objects.create_user("cataloger", password="pw"))
    return client


def _text(response):
    return " ".join(strip_tags(response.content.decode()).split())


class TestThePage:
    def test_a_ticked_record_is_included(self, client):
        scan = scan_with(NLI, LC)
        client.post(confirm_url(scan), {"include": [candidate_key(LC)]})
        record = Record.objects.get()
        assert record.title_romanized == "Sefer ha-Kuzari"
        assert record.other_sources.get().catalog == "LC"

    def test_one_left_out_gives_nothing(self, client):
        client.post(confirm_url(scan_with(NLI, LC)))
        record = Record.objects.get()
        assert record.title_romanized == ""
        assert not record.other_sources.exists()

    def test_a_record_for_another_book_is_not_offered(self, client):
        other = {"title": "Moreh nevukhim", "source_catalog": "LC"}
        scan = scan_with(NLI, other)
        assert client.get(confirm_url(scan)).context["offers"] == []
        client.post(confirm_url(scan), {"include": [candidate_key(other)]})
        assert not Record.objects.exists()

    def test_one_that_is_gone_is_not_passed_over(self, client):
        """The scan was searched again while the page was open."""
        response = client.post(
            confirm_url(scan_with(NLI, LC)),
            {"include": ["0" * 16, candidate_key(LC)], "notes": "Signed"},
        )
        text = response.content.decode()
        assert "searched for again" in text
        assert "Signed" in text
        assert f'value="{candidate_key(LC)}"' in text
        assert not Record.objects.exists()

    def test_the_record_page_has_the_marc_of_both(self, client):
        def marc(number):
            return {"leader": "", "fields": [{"001": number}]}

        record = _add(
            {**NLI, "source_marc": marc("990012345")},
            {**LC, "source_marc": marc("73950123")},
        )
        url = reverse("catalog:record_detail", args=[record.record_id, "-"])
        text = _text(client.get(url, follow=True))
        assert "subjects, call number and LCCN from the Library of" in text
        assert "National Library of Israel 001 990012345" in text
        assert "Library of Congress 001 73950123" in text

    def test_the_preview_says_where_it_came_from(self, client):
        record = _add(NLI, LC)
        page = client.get(reverse("record_preview", args=[record.record_id]))
        assert "LCCN from the Library of Congress" in _text(page)
