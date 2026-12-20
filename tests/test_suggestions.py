"""What the record form's pickers offer, and what they leave out."""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from catalog.language_codes import language_name
from catalog.marc_languages import MARC_LANGUAGES
from catalog.models import Author, Location, Publisher, Record, Subject
from catalog.relators import CHOICES, COMMON_ROLES, EVERYDAY_WORDS
from ingest.suggestions import OTHER_LANGUAGE_NAMES, suggest


def _labels(kind, text):
    return [offer["label"] for offer in suggest(kind, text)["results"]]


@pytest.mark.django_db
class TestLanguages:
    @pytest.mark.parametrize(
        "typed, name",
        [
            ("heb", "Hebrew"),
            ("Hebrew", "Hebrew"),
            ("עברית", "Hebrew"),
            ("yid", "Yiddish"),
            ("ara", "Arabic"),
            ("farsi", "Persian"),
            ("judeo-spanish", "Ladino"),
            ("ger", "German"),
            ("aramaic", "Aramaic"),
        ],
    )
    def test_the_one_meant_comes_first(self, typed, name):
        assert _labels("language", typed)[0] == name

    def test_only_the_marc_list_is_offered(self):
        assert _labels("language", "ancient hebrew") == []
        assert _labels("language", "sayyid") == []

    def test_a_code_is_not_found_by_part_of_it(self):
        assert _labels("language", "jrb") == ["Judeo-Arabic"]
        assert _labels("language", "jr") == []

    def test_before_typing_the_ones_in_use_are_offered_most_used_first(self):
        for code in ("yid", "heb", "yid", "|||", ""):
            Record.objects.create(title="Bukh", language=code)
        assert _labels("language", "") == ["Yiddish", "Hebrew"]

    def test_every_language_on_the_list_has_a_name(self):
        assert [c for c in MARC_LANGUAGES if language_name(c) == c] == []

    def test_other_names_belong_to_languages_on_the_list(self):
        assert set(OTHER_LANGUAGE_NAMES) <= set(MARC_LANGUAGES)


class TestRoles:
    def test_before_typing_the_common_ones_are_offered_and_explained(self):
        offers = suggest("role", "")["results"]
        assert [offer["value"] for offer in offers] == list(COMMON_ROLES)
        assert all(offer["detail"] for offer in offers)

    @pytest.mark.parametrize(
        "typed, name",
        [
            ("ed", "editor"),
            ("translation", "translator"),
            ("foreword", "writer of foreword"),
            ("pictures", "illustrator"),
            ("переводчик", "translator"),
            ("עורך", "editor"),
            ("perush", "writer of added commentary"),
        ],
    )
    def test_everyday_words_find_the_role(self, typed, name):
        assert _labels("role", typed)[0] == name

    def test_owning_a_copy_is_not_a_role_in_the_book(self):
        assert "own" not in CHOICES
        assert _labels("role", "former owner") == []

    def test_every_word_and_explanation_belongs_to_a_role_on_offer(self):
        assert set(COMMON_ROLES) | set(EVERYDAY_WORDS) <= set(CHOICES)


@pytest.mark.django_db
class TestWhatTheCatalogHas:
    @pytest.fixture(autouse=True)
    def record(self):
        record = Record.objects.create(title="Sefer ha-Kuzari")
        record.authors.add(
            Author.objects.create(
                name="יהודה הלוי",
                name_romanized="Yehudah ha-Leṿi",
                variant_names=["Judah Halevi"],
            )
        )
        record.publishers.add(
            Publisher.objects.create(name="Mosad Byaliḳ", place="Jerusalem")
        )
        record.subjects.add(Subject.objects.create(heading="Jews -- History"))
        record.locations.add(Location.objects.create(label="Shelf 4a"))
        return record

    @pytest.mark.parametrize(
        "kind, typed, label",
        [
            ("person", "יהודה", "יהודה הלוי"),
            ("person", "levi", "יהודה הלוי"),
            ("person", "halevi judah", "יהודה הלוי"),
            ("person", "halevi yehudah", "יהודה הלוי"),
            ("person", "yehudah ha-l", "יהודה הלוי"),
            ("publisher", "byalik", "Mosad Byaliḳ"),
            ("subject", "history jews", "Jews -- History"),
            ("shelf", "4", "Shelf 4a"),
        ],
    )
    def test_is_found_by_any_form_of_its_name(self, kind, typed, label):
        assert _labels(kind, typed) == [label]

    def test_says_how_many_records_have_it(self):
        Record.objects.create(title="Another").publishers.add(
            Publisher.objects.get()
        )
        assert (
            suggest("publisher", "mosad")["results"][0]["detail"]
            == "Jerusalem · 2 records"
        )

    def test_one_on_no_record_is_not_offered(self):
        Author.objects.create(name="Yehudit, Misspelled")
        assert _labels("person", "yehudit") == []

    def test_a_shelf_is_offered_before_it_has_a_book(self):
        Location.objects.create(label="Shelf 1")
        assert _labels("shelf", "") == ["Shelf 1", "Shelf 4a"]
        assert _labels("shelf", "shelf") == ["Shelf 4a", "Shelf 1"]

    def test_a_name_the_catalog_has_is_not_offered_as_new(self):
        assert suggest("person", "judah halevi")["exact"]
        assert not suggest("person", "judah")["exact"]

    def test_a_name_that_differs_by_a_hyphen_can_still_be_new(self, record):
        record.authors.add(Author.objects.create(name="Bar-On"))
        assert _labels("person", "Baron") == ["Bar-On"]
        assert not suggest("person", "Baron")["exact"]
        assert suggest("person", "bar on")["exact"]

    def test_a_name_that_only_sounds_the_same_comes_last(self, record):
        for name in ("Grade, Ḥayim", "Chaim of Volozhin"):
            record.authors.add(Author.objects.create(name=name))
        assert _labels("person", "chaim") == [
            "Chaim of Volozhin",
            "Grade, Ḥayim",
        ]

    def test_another_spelling_of_a_name_can_still_be_new(self, record):
        record.authors.add(Author.objects.create(name="Grade, Ḥayim"))
        offered = suggest("person", "Grade, Chaim")
        assert [each["label"] for each in offered["results"]] == [
            "Grade, Ḥayim"
        ]
        assert not offered["exact"]

    def test_the_list_of_other_spellings_is_not_used(self, record):
        record.authors.add(Author.objects.create(name="Moyshe Kulbak"))
        assert _labels("person", "moshe") == []

    def test_a_language_or_a_role_is_not_offered_by_its_sound(self):
        assert _labels("language", "yidisch") == []
        assert _labels("role", "aughthor") == []

    def test_shelves_are_listed_before_typing_and_people_are_not(self):
        assert _labels("shelf", "") == ["Shelf 4a"]
        assert _labels("person", "") == []


@pytest.mark.django_db
class TestView:
    def test_needs_a_login(self, client):
        response = client.get(reverse("suggestions", args=["language"]))
        assert response.status_code == 302

    def test_answers_in_json(self, client):
        client.force_login(User.objects.create_user("cataloger"))
        response = client.get(
            reverse("suggestions", args=["language"]), {"q": "heb"}
        )
        assert response.json()["results"][0] == {
            "value": "heb",
            "label": "Hebrew",
            "detail": "",
        }

    def test_there_is_no_picker_for_anything_else(self, client):
        client.force_login(User.objects.create_user("cataloger"))
        response = client.get(reverse("suggestions", args=["password"]))
        assert response.status_code == 404
