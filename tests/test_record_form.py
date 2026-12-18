"""The record form: what it shows when it is saved is what the record
has, and a language or a role has to be on its list.
"""

import json
import unicodedata

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from catalog.models import Author, Location, Publisher, Record, Subject
from catalog.search import ensure_fts_table, search_records
from ingest.forms import RecordForm


def _roles(record):
    return list(record.contributions.values_list("author__name", "roles"))


@pytest.fixture
def cataloger(client, db):
    ensure_fts_table()
    client.force_login(User.objects.create_user("cataloger"))
    return client


@pytest.fixture
def record(db):
    record = Record.objects.create(
        title="The social life of information",
        language="eng",
        place_of_publication="Boston",
        source_marc={"leader": "", "fields": []},
        source_catalog="LC",
    )
    for name, roles in (("Brown, John", ["aut"]), ("Duguid, Paul", ["aut"])):
        record.add_contributor(Author.objects.create(name=name), roles)
    record.publishers.add(Publisher.objects.create(name="HBS Press"))
    record.subjects.add(
        Subject.objects.create(heading="Information society", source="LC")
    )
    record.locations.add(Location.objects.create(label="Shelf A"))
    return record


def _as_shown(record):
    """What the browser posts when nothing on the form is changed."""
    form = RecordForm(instance=record)
    values = {name: form[name].value() for name in form.fields}
    return {k: "" if v is None else v for k, v in values.items()}


def _save(client, record, **changes):
    changes = {
        name: value if isinstance(value, str) else json.dumps(value)
        for name, value in changes.items()
    }
    return client.post(
        reverse("edit_record", args=[record.record_id]),
        {**_as_shown(record), **changes},
    )


class TestSavingWhatIsShown:
    def test_saving_without_a_change_changes_nothing(self, cataloger, record):
        before = list(record.contributions.values_list("pk", flat=True))
        assert _save(cataloger, record).status_code == 302
        assert (
            list(record.contributions.values_list("pk", flat=True)) == before
        )
        assert record.publishers.count() == 1
        assert record.subjects.count() == 1
        assert record.locations.count() == 1

    def test_a_corrected_name_replaces_the_wrong_one(self, cataloger, record):
        people = json.loads(_as_shown(record)["people"])
        people[1] = {"value": None, "label": "Duguid, Paula", "roles": []}
        _save(cataloger, record, people=people)
        assert _roles(record) == [
            ("Brown, John", ["aut"]),
            ("Duguid, Paula", []),
        ]

    def test_a_book_moved_to_another_shelf_is_on_that_one_alone(
        self, cataloger, record
    ):
        _save(cataloger, record, shelves=[{"label": "Shelf B"}])
        assert [str(shelf) for shelf in record.locations.all()] == ["Shelf B"]

    def test_everything_can_be_taken_off(self, cataloger, record):
        _save(
            cataloger,
            record,
            people=[],
            publishers=[],
            subjects=[],
            shelves=[],
            language="",
        )
        record.refresh_from_db()
        assert record.language == ""
        for things in (
            record.authors,
            record.publishers,
            record.subjects,
            record.locations,
        ):
            assert not things.exists()

    def test_people_are_kept_in_the_order_shown(self, cataloger, record):
        people = json.loads(_as_shown(record)["people"])
        _save(cataloger, record, people=people[::-1])
        assert [name for name, _ in _roles(record)] == [
            "Duguid, Paul",
            "Brown, John",
        ]

    def test_somebody_listed_twice_has_the_roles_of_both(
        self, cataloger, record
    ):
        _save(
            cataloger,
            record,
            people=[
                {"label": "Brown, John", "roles": [{"value": "aut"}]},
                {"label": "Brown, John", "roles": [{"value": "ill"}]},
            ],
        )
        assert _roles(record) == [("Brown, John", ["aut", "ill"])]

    def test_search_finds_what_was_added_and_not_what_was_removed(
        self, cataloger, record
    ):
        _save(cataloger, record, people=[{"label": "Scholem, Gershom"}])
        assert record in search_records("Scholem")
        assert record not in search_records("Duguid")

    def test_the_catalogs_own_record_is_kept(self, cataloger, record):
        _save(cataloger, record, people=[])
        record.refresh_from_db()
        assert record.source_marc == {"leader": "", "fields": []}
        assert record.source_catalog == "LC"


class TestAddingNew:
    def test_a_name_the_catalog_has_is_not_added_again(
        self, cataloger, record
    ):
        _save(cataloger, record, people=[{"label": "Brown, John"}])
        assert Author.objects.filter(name="Brown, John").count() == 1

    def test_a_name_in_the_other_unicode_form_is_not_added_again(
        self, cataloger, record
    ):
        author = Author.objects.create(name="Baḥya ben Joseph")
        typed = unicodedata.normalize("NFD", author.name)
        assert typed != author.name
        _save(cataloger, record, people=[{"label": typed}])
        assert record.authors.get() == author

    def test_one_deleted_while_the_form_was_open_is_added_by_name(
        self, cataloger, record
    ):
        shown = _as_shown(record)
        record.locations.get().delete()
        cataloger.post(reverse("edit_record", args=[record.record_id]), shown)
        assert record.locations.get().label == "Shelf A"

    def test_a_new_publisher_is_where_the_book_was_published(
        self, cataloger, record
    ):
        _save(cataloger, record, publishers=[{"label": "Beacon Press"}])
        assert record.publishers.get().place == "Boston"

    def test_a_new_subject_is_the_catalogs_own(self, cataloger, record):
        _save(cataloger, record, subjects=[{"label": "Work"}])
        assert record.subjects.get().source == "local"

    def test_nothing_is_added_when_the_form_is_refused(
        self, cataloger, record
    ):
        _save(cataloger, record, title="", shelves=[{"label": "Shelf Z"}])
        assert not Location.objects.filter(label="Shelf Z").exists()


class TestOnlyWhatIsOnTheList:
    @pytest.mark.parametrize("language", ["hebrew", "he", "xx!", "HEB"])
    def test_another_language_is_refused(self, cataloger, record, language):
        response = _save(cataloger, record, language=language)
        errors = response.context["form"].errors
        assert "not on the list of languages" in errors["language"][0]
        record.refresh_from_db()
        assert record.language == "eng"

    @pytest.mark.parametrize("role", ["transaltor", "editor, translator"])
    def test_another_role_is_refused(self, cataloger, record, role):
        response = _save(
            cataloger,
            record,
            people=[{"label": "Brown, John", "roles": [{"value": role}]}],
        )
        errors = response.context["form"].errors
        assert f"“{role}” is not on the list of roles" in errors["people"][0]
        assert len(_roles(record)) == 2

    def test_a_catalogs_own_language_and_role_can_stay(
        self, cataloger, record
    ):
        Record.objects.filter(pk=record.pk).update(language="|||")
        record.refresh_from_db()
        record.contributions.filter(author__name="Duguid, Paul").update(
            roles=["pianist"]
        )
        assert _save(cataloger, record, subtitle="New").status_code == 302
        record.refresh_from_db()
        assert record.language == "|||"
        assert _roles(record)[1] == ("Duguid, Paul", ["pianist"])

    def test_a_catalogs_own_role_is_not_for_anybody_else(
        self, cataloger, record
    ):
        record.contributions.filter(author__name="Duguid, Paul").update(
            roles=["pianist"]
        )
        people = json.loads(_as_shown(record)["people"])
        people[0]["roles"] = people[1]["roles"]
        response = _save(cataloger, record, people=people)
        assert "people" in response.context["form"].errors

    def test_a_refused_form_keeps_what_was_chosen(self, cataloger, record):
        response = _save(
            cataloger, record, title="", shelves=[{"label": "Shelf Z"}]
        )
        chosen = response.context["form"].chosen
        assert chosen["shelves"] == [{"label": "Shelf Z"}]
        assert chosen["language"] == [{"value": "eng", "label": "English"}]

    @pytest.mark.parametrize(
        "posted",
        [
            "not json",
            "null",
            "5",
            "[5]",
            '["a"]',
            "[{}]",
            '[{"label": "A", "value": "x"}]',
            '[{"label": "A", "value": [1]}]',
            '[{"label": "A", "roles": ["aut"]}]',
            '[{"label": "A", "roles": 5}]',
        ],
    )
    def test_what_no_picker_sends_is_refused(self, cataloger, record, posted):
        response = _save(cataloger, record, people=posted)
        assert response.status_code == 200
        assert "people" in response.context["form"].errors
        assert len(_roles(record)) == 2

    def test_a_name_too_long_to_store_is_refused(self, cataloger, record):
        response = _save(cataloger, record, shelves=[{"label": "a" * 256}])
        assert (
            "255 characters" in response.context["form"].errors["shelves"][0]
        )


def test_an_abandoned_import_does_not_fill_in_a_new_record(cataloger):
    session = cataloger.session
    session["candidate"] = {"title": "Another book", "source_catalog": "LC"}
    session.save()
    form = cataloger.get(reverse("manual_entry")).context["form"]
    assert form["title"].value() is None

    cataloger.post(reverse("manual_entry"), {"title": "Bukh"})
    assert Record.objects.get().source_catalog == ""


@pytest.mark.parametrize(
    "language, role, refused",
    [
        ("hebrew", "editor", "not on the list of languages"),
        ("heb", "transaltor", "not on the list of roles"),
        ("heb", "editor", None),
    ],
)
def test_the_admin_holds_to_the_same_lists(
    admin_client, record, language, role, refused
):
    ensure_fts_table()
    contribution = record.contributions.first()
    record.contributions.exclude(pk=contribution.pk).delete()
    url = reverse("admin:catalog_record_change", args=[record.pk])
    response = admin_client.post(
        url,
        {
            "title": record.title,
            "date_of_publication_precision": "year",
            "language": language,
            "contributions-TOTAL_FORMS": "1",
            "contributions-INITIAL_FORMS": "1",
            "contributions-0-id": contribution.pk,
            "contributions-0-record": record.pk,
            "contributions-0-author": contribution.author_id,
            "contributions-0-roles": role,
            "external_identifiers-TOTAL_FORMS": "0",
            "external_identifiers-INITIAL_FORMS": "0",
            "title_page_images-TOTAL_FORMS": "0",
            "title_page_images-INITIAL_FORMS": "0",
        },
    )
    if refused:
        assert refused in response.content.decode()
    else:
        assert response.status_code == 302
        record.refresh_from_db()
        assert record.language == "heb"
        assert _roles(record) == [("Brown, John", ["edt"])]
