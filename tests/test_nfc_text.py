import importlib
import unicodedata

import pytest
from django.apps import apps
from django.db import connection

from catalog.models import (
    Author,
    Location,
    Publisher,
    Record,
    Series,
    Subject,
)

COMPOSED = "Baḥya ben Joseph ibn Paḳuda"
DECOMPOSED = unicodedata.normalize("NFD", COMPOSED)

migration = importlib.import_module("catalog.migrations.0011_nfc_text")


def test_the_two_forms_differ():
    # The premise of every test below.
    assert DECOMPOSED != COMPOSED
    assert unicodedata.normalize("NFC", DECOMPOSED) == COMPOSED


def store_raw(model, pk, field, value):
    """Write *value* as it is, past the field's normalization, the way
    rows written before it hold their text."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {model._meta.db_table} SET {field} = %s WHERE id = %s",
            [value, pk],
        )


def read_raw(model, pk, field):
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {field} FROM {model._meta.db_table} WHERE id = %s", [pk]
        )
        return cursor.fetchone()[0]


@pytest.mark.django_db
class TestStoredText:
    def test_a_decomposed_title_is_stored_composed(self):
        record = Record.objects.create(title=DECOMPOSED)
        assert record.title == COMPOSED
        assert read_raw(Record, record.pk, "title") == COMPOSED

    def test_an_edit_is_stored_composed(self):
        author = Author.objects.create(name="placeholder")
        author.name = DECOMPOSED
        author.save()
        assert read_raw(Author, author.pk, "name") == COMPOSED

    def test_a_lookup_in_either_form_finds_the_stored_value(self):
        author = Author.objects.create(name=COMPOSED)
        assert Author.objects.get(name=DECOMPOSED) == author
        found, created = Author.objects.get_or_create(name=DECOMPOSED)
        assert (found, created) == (author, False)

    def test_hebrew_points_are_put_in_canonical_order(self):
        # Dagesh before qamats is how a keyboard may type them; Unicode
        # orders qamats first. The letters themselves are untouched.
        typed = "בָּית"
        subject = Subject.objects.create(heading=typed)
        assert subject.heading == "בָּית"
        assert len(subject.heading) == len(typed)


@pytest.mark.django_db
class TestMigratingStoredText:
    @pytest.fixture(autouse=True)
    def models_that_remain(self, monkeypatch):
        """The function is run here with the live registry, not the one
        the migration had, so it skips the models removed since then."""
        live = apps.get_app_config("catalog").models
        monkeypatch.setattr(
            migration,
            "TEXT_FIELDS",
            {
                name: fields
                for name, fields in migration.TEXT_FIELDS.items()
                if name in live
            },
        )

    def run(self):
        migration.normalize_stored_text(apps, None)

    def test_stored_values_are_normalized(self):
        record = Record.objects.create(title="x")
        store_raw(Record, record.pk, "title", DECOMPOSED)
        self.run()
        assert read_raw(Record, record.pk, "title") == COMPOSED

    def test_authors_differing_only_in_form_become_one(self):
        first = Author.objects.create(name=COMPOSED)
        second = Author.objects.create(
            name="placeholder", name_romanized="Bahya ibn Pakuda"
        )
        store_raw(Author, second.pk, "name", DECOMPOSED)
        one = Record.objects.create(title="Ḥovot ha-levavot")
        two = Record.objects.create(title="Duties of the heart")
        both = Record.objects.create(title="Selections")
        one.authors.add(first)
        two.authors.add(second)
        both.authors.add(first, second)

        self.run()

        survivor = Author.objects.get()
        assert survivor.pk == first.pk
        assert survivor.name == COMPOSED
        assert survivor.name_romanized == "Bahya ibn Pakuda"
        assert set(survivor.records.all()) == {one, two, both}
        assert list(both.authors.all()) == [survivor]

    def test_a_publisher_keeps_the_series_that_named_its_twin(self):
        first = Publisher.objects.create(name=COMPOSED)
        second = Publisher.objects.create(name="placeholder")
        store_raw(Publisher, second.pk, "name", DECOMPOSED)
        series = Series.objects.create(title="Series", publisher=second)

        self.run()

        series.refresh_from_db()
        assert series.publisher_id == first.pk
        assert Publisher.objects.count() == 1

    def test_locations_with_one_label_in_two_forms_become_one(self):
        # The label is unique, so the two rows could not both be
        # normalized without merging them first.
        first = Location.objects.create(label=COMPOSED)
        second = Location.objects.create(label="placeholder")
        store_raw(Location, second.pk, "label", DECOMPOSED)
        record = Record.objects.create(title="x")
        record.locations.add(second)

        self.run()

        assert list(record.locations.all()) == [first]
        assert Location.objects.count() == 1

    def test_distinct_names_are_not_merged(self):
        Author.objects.create(name="Cohen, David")
        Author.objects.create(name="Cohen, Daniel")
        self.run()
        assert Author.objects.count() == 2
