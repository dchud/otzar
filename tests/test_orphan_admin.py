"""Deleting the headings no record is under, in the admin."""

import pytest
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth.models import Permission

from catalog.models import Author, Location, Publisher, Record, Series, Subject

ACTION = "delete_orphans"

# Each list with the action, and how to make a heading in it.
HEADINGS = [
    ("author", lambda name: Author.objects.create(name=name)),
    ("subject", lambda name: Subject.objects.create(heading=name)),
    ("publisher", lambda name: Publisher.objects.create(name=name)),
    ("series", lambda name: Series.objects.create(title=name)),
    ("location", lambda name: Location.objects.create(label=name)),
]


def _list(model):
    return f"/admin/catalog/{model}/"


def _offered(response):
    """The names of the actions the list offers."""
    form = response.context.get("action_form")
    return dict(form.fields["action"].choices) if form else {}


def _staff(client, django_user_model, *codenames):
    user = django_user_model.objects.create_user(
        "helper", password="x", is_staff=True
    )
    user.user_permissions.set(
        Permission.objects.filter(codename__in=codenames)
    )
    client.force_login(user)
    return client


@pytest.mark.django_db
@pytest.mark.parametrize(("model", "make"), HEADINGS)
class TestDeletingOrphans:
    def test_deletes_only_those_with_no_records(
        self, admin_client, model, make
    ):
        orphan, linked = make("Without"), make("With")
        linked.records.add(Record.objects.create(title="A book"))
        response = admin_client.post(
            _list(model),
            {"action": ACTION, ACTION_CHECKBOX_NAME: [orphan.pk, linked.pk]},
        )
        assert response.status_code == 302
        assert list(type(orphan).objects.all()) == [linked]

    def test_is_offered_to_an_account_that_may_delete(
        self, client, django_user_model, model, make
    ):
        staff = _staff(
            client, django_user_model, f"view_{model}", f"delete_{model}"
        )
        assert ACTION in _offered(staff.get(_list(model)))

    def test_is_not_offered_to_an_account_that_may_not(
        self, client, django_user_model, model, make
    ):
        staff = _staff(client, django_user_model, f"view_{model}")
        response = staff.get(_list(model))
        assert response.status_code == 200
        assert ACTION not in _offered(response)

    def test_does_nothing_for_an_account_that_may_not(
        self, client, django_user_model, model, make
    ):
        orphan = make("Without")
        staff = _staff(client, django_user_model, f"view_{model}")
        staff.post(
            _list(model), {"action": ACTION, ACTION_CHECKBOX_NAME: [orphan.pk]}
        )
        assert type(orphan).objects.filter(pk=orphan.pk).exists()
