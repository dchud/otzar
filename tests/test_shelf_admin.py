"""Merging shelves in the admin."""

import pytest
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.models import LogEntry
from django.contrib.messages import get_messages
from django.utils.html import strip_tags

from catalog.models import Location, Record

LIST = "/admin/catalog/location/"


@pytest.fixture
def staff(client, django_user_model):
    client.force_login(
        django_user_model.objects.create_superuser("owner", password="x")
    )
    return client


@pytest.fixture
def shelves(db):
    """Three names for one shelf, and a shelf of its own."""
    names = ("Basement, right", "Basement right", "Right, basement", "Hall")
    return [Location.objects.create(label=name) for name in names]


@pytest.fixture
def books(shelves):
    """Two on the first shelf, one on the second, one on both the second
    and the third, and one in the hall."""
    right, also_right, third, hall = shelves
    places = [[right], [right], [also_right], [also_right, third], [hall]]
    books = []
    for number, on in enumerate(places):
        book = Record.objects.create(title=f"Book {number}")
        book.locations.set(on)
        books.append(book)
    return books


def _merge(staff, shelves, **data):
    return staff.post(
        LIST,
        {
            "action": "merge",
            ACTION_CHECKBOX_NAME: [shelf.pk for shelf in shelves],
            **data,
        },
    )


def _names():
    return set(Location.objects.values_list("label", flat=True))


@pytest.mark.django_db
class TestMergingShelves:
    def test_asks_first_and_offers_the_fullest(self, staff, shelves, books):
        response = _merge(staff, shelves[:3])
        form = response.context["form"]
        labels = [strip_tags(radio.choice_label) for radio in form["keep"]]
        assert sorted(labels[:2]) == [
            "Basement right (2 records)",
            "Basement, right (2 records)",
        ]
        assert labels[2] == "Right, basement (1 record)"
        assert form["keep"].initial == response.context["shelves"][0]
        assert len(_names()) == 4

    def test_every_book_is_on_the_one_kept(self, staff, shelves, books):
        right, *_, hall = shelves
        response = _merge(staff, shelves[:3], keep=right.pk, name="")
        assert response.status_code == 302
        assert _names() == {"Basement, right", "Hall"}
        for book in books[:4]:
            assert list(book.locations.all()) == [right]
        assert list(books[4].locations.all()) == [hall]

    def test_a_book_keeps_its_other_shelves(self, staff, shelves, books):
        right, also_right, _, hall = shelves
        books[2].locations.add(hall)
        _merge(staff, [right, also_right], keep=right.pk, name="")
        assert set(books[2].locations.all()) == {right, hall}

    def test_says_what_was_done_and_records_it(self, staff, shelves, books):
        right, also_right, *_ = shelves
        response = _merge(
            staff, [right, also_right], keep=right.pk, name="Basement 1"
        )
        (message,) = get_messages(response.wsgi_request)
        assert "Basement, right" in str(message)
        assert "“Basement 1” has 4 records." in str(message)
        entry = LogEntry.objects.get()
        assert entry.object_id == str(right.pk)
        assert "Basement right" in entry.change_message

    def test_a_new_name_can_be_given(self, staff, shelves, books):
        _merge(staff, shelves[:3], keep=shelves[0].pk, name="  Basement  1 ")
        assert _names() == {"Basement 1", "Hall"}
        assert Location.objects.get(label="Basement 1").records.count() == 4

    def test_a_new_name_can_be_one_of_those_merged(
        self, staff, shelves, books
    ):
        right, also_right, *_ = shelves
        _merge(staff, shelves[:3], keep=right.pk, name="Basement right")
        assert _names() == {"Basement right", "Hall"}
        assert also_right.records.count() == 4

    def test_the_name_of_another_shelf_is_refused(self, staff, shelves, books):
        response = _merge(staff, shelves[:3], keep=shelves[0].pk, name="Hall")
        assert "another shelf called “Hall”" in response.content.decode()
        assert len(_names()) == 4

    def test_a_hebrew_name_is_set_apart_from_its_count(self, staff, books):
        """In a line read left to right, the count stays after the name
        and its brackets stay round it."""
        cellar, upstairs = (
            Location.objects.create(label=label) for label in ("מרתף", "Up")
        )
        for book in books[:3]:
            book.locations.add(cellar)
        html = _merge(staff, [cellar, upstairs]).content.decode()
        assert '<bdi dir="rtl" lang="he">מרתף</bdi> (3 records)' in html

    def test_one_shelf_is_not_enough(self, staff, shelves):
        response = _merge(staff, shelves[:1])
        (message,) = get_messages(response.wsgi_request)
        assert str(message) == "Select two shelves or more."
        assert len(_names()) == 4
