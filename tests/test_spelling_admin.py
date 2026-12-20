"""The admin pages for the list of other spellings."""

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.utils.html import strip_tags

from catalog import sounds
from catalog.admin import ALREADY_JOINED
from catalog.forms import SpellingGroupForm
from catalog.models import Record, SpellingGroup
from catalog.search import ensure_fts_table, index_record, search

LIST = "/admin/catalog/spellinggroup/"


@pytest.fixture
def staff(client, django_user_model):
    client.force_login(
        django_user_model.objects.create_superuser("owner", password="x")
    )
    return client


@pytest.fixture
def group(db):
    SpellingGroup.objects.all().delete()
    return SpellingGroup.objects.create(spellings="Shabbat\nShabbos")


def _form(spellings):
    return SpellingGroupForm({"spellings": spellings, "kind": "spelling"})


@pytest.mark.django_db
class TestTheForm:
    @pytest.mark.parametrize(
        "typed",
        [
            "Shabbat\nShabbos",
            "  Shabbat \r\n\r\n\tShabbos\r\n\r\n",
            "Shabbat\nshabbat\nShabbos\nSHABBOS",
            "Shabbat, Shabbos",
            "Shabbat; Shabbos,",
        ],
    )
    def test_what_is_typed_is_tidied(self, typed):
        form = _form(typed)
        assert form.is_valid()
        assert form.cleaned_data["spellings"] == "Shabbat\nShabbos"

    @pytest.mark.parametrize("typed", ["Shabbat", "Shabbat\nshabbat\n"])
    def test_a_group_of_one_is_refused(self, typed):
        (message,) = _form(typed).errors["spellings"]
        assert message == (
            "Give two spellings or more, one to a line. A group of one "
            "joins nothing."
        )

    @pytest.mark.parametrize("typed", ["Shabbat Shabbos", "Shabbat\n?!"])
    def test_a_line_that_is_not_a_word_is_refused(self, typed):
        (message,) = _form(typed).errors["spellings"]
        assert "is not one word" in message

    def test_words_with_a_hyphen_or_an_apostrophe_are_one(self):
        assert _form("be-Av\nB'Av").is_valid()

    def test_says_what_a_group_does_and_what_needs_none(self, staff):
        html = staff.get(f"{LIST}add/").content.decode()
        assert "A search for any of these finds all of them." in html
        assert "Already joined" in html
        assert "Chaim, Khayim, Ḥayim, Haim" in html


def _save(client, spellings, pk=None, **fields):
    """Saves the form, and returns what the page then says."""
    response = client.post(
        f"{LIST}{pk}/change/" if pk else f"{LIST}add/",
        {"spellings": spellings, "kind": "spelling", "is_on": "on", **fields},
    )
    assert response.status_code == 302, response.context["errors"]
    return [str(each) for each in get_messages(response.wsgi_request)]


@pytest.mark.parametrize("what, spellings", ALREADY_JOINED)
def test_what_the_form_says_is_already_joined_is(what, spellings):
    places = {sounds.place(each) for each in spellings}
    assert len(places) == 1
    assert not places.pop().startswith(sounds.NO_KEY)


class TestSaving:
    def test_a_new_group_holds_at_the_next_search(self, staff, group):
        ensure_fts_table()
        index_record(Record.objects.create(title="Khanike"))
        assert search("Hanukkah") == []
        _save(staff, "Hanukkah\nKhanike")
        assert len(search("Hanukkah")) == 1

    def test_a_spelling_in_another_group_is_named_and_saved(
        self, staff, group
    ):
        said = _save(staff, "Shabbos\nShabes")
        assert any(
            "“Shabbos” is also in the group Shabbat, Shabbos." in each
            for each in said
        )
        assert SpellingGroup.objects.count() == 2

    def test_a_group_that_is_off_is_said_to_be(self, staff, group):
        SpellingGroup.objects.update(is_on=False)
        said = _save(staff, "Shabbos\nShabes")
        assert any("Shabbat, Shabbos, which is off." in each for each in said)

    def test_several_spellings_in_another_group_are_named_together(
        self, staff, group
    ):
        said = _save(staff, "Shabbos\nShabbat\nShabes")
        assert any(
            "“Shabbos”, “Shabbat” are also in the group" in each
            for each in said
        )

    def test_a_line_that_adds_nothing_is_named(self, staff, group):
        said = _save(staff, "Chaim\nḤayim\nChayem")
        assert any("“Ḥayim” adds nothing" in each for each in said)
        assert not any("“Chayem” adds nothing" in each for each in said)

    def test_nothing_is_said_when_the_spellings_did_not_change(
        self, staff, group
    ):
        SpellingGroup.objects.create(spellings="Shabbos\nShabes")
        said = _save(staff, "Shabbat\nShabbos", pk=group.pk, note="Sabbath")
        assert not any("also in" in each for each in said)


@pytest.mark.django_db
class TestTheListPage:
    def test_has_a_name_a_person_would_look_for(self, staff):
        assert ">Other spellings</a>" in staff.get("/admin/").content.decode()
        assert "Other spellings" in staff.get(LIST).content.decode()

    def test_a_group_is_shown_in_the_order_it_was_typed(self, staff, group):
        (row,) = staff.get(LIST).context["cl"].result_list
        line = site.get_model_admin(SpellingGroup).group(row)
        assert strip_tags(line) == "Shabbat, Shabbos"

    @pytest.mark.parametrize(
        "typed, found",
        [
            ("shabbos", ["Shabbat"]),
            ("SHABB", ["Shabbat"]),
            ("Shabát", ["Shabbat"]),
            ("תכנית", ["תכנית"]),
            ("תָכנית", ["תכנית"]),
            ("chanuka", ["Hanukkah"]),
            ("Vilna", []),
        ],
    )
    def test_finds_a_group_by_any_spelling_in_it(
        self, staff, group, typed, found
    ):
        for spellings in ("תכנית\nתוכנית", "Hanukkah\nKhanike"):
            SpellingGroup.objects.create(spellings=spellings)
        listed = staff.get(LIST, {"q": typed}).context["cl"].result_list
        assert [each.lines[0] for each in listed] == found

    def test_filters_by_on_or_off_and_by_kind(self, staff, group):
        SpellingGroup.objects.create(
            spellings="Levi\nLevy", kind="last-name", is_on=False
        )
        for params, found in (
            ({"on": "yes"}, ["Shabbat"]),
            ({"on": "no"}, ["Levi"]),
            ({"kind__exact": "last-name"}, ["Levi"]),
            ({}, ["Levi", "Shabbat"]),
        ):
            listed = staff.get(LIST, params).context["cl"].result_list
            assert [each.lines[0] for each in listed] == found

    @pytest.mark.parametrize(
        "action, is_on, said",
        [
            ("turn_off", False, "Turned off 2 groups."),
            ("turn_on", True, "Turned on 2 groups."),
        ],
    )
    def test_turns_several_on_or_off(self, staff, group, action, is_on, said):
        SpellingGroup.objects.create(spellings="Levi\nLevy", is_on=not is_on)
        response = staff.post(
            LIST,
            {
                "action": action,
                "_selected_action": list(
                    SpellingGroup.objects.values_list("pk", flat=True)
                ),
            },
            follow=True,
        )
        assert said in response.content.decode()
        assert not SpellingGroup.objects.exclude(is_on=is_on)

    @pytest.mark.parametrize("allowed", ["view", "change"])
    def test_only_who_may_change_the_list_can_turn_groups_off(
        self, client, django_user_model, group, allowed
    ):
        user = django_user_model.objects.create_user(
            "helper", password="x", is_staff=True
        )
        user.user_permissions.add(
            Permission.objects.get(codename=f"{allowed}_spellinggroup")
        )
        client.force_login(user)
        client.post(
            LIST, {"action": "turn_off", "_selected_action": [group.pk]}
        )
        group.refresh_from_db()
        assert group.is_on == (allowed == "view")
