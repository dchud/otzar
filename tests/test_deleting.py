"""Deleting a record: where the button posts, and what goes with it."""

import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import connection

from catalog import views
from catalog.models import Record, RecordCover, TitlePageImage
from catalog.search import (
    FTS_TABLE,
    ensure_fts_table,
    index_record,
    search_records,
)


@pytest.fixture
def staff(client, db):
    user = get_user_model().objects.create_superuser("admin", password="x")
    client.force_login(user)
    return client


@pytest.fixture
def images(settings, tmp_path):
    """Where images are kept, empty at the start."""
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _illustrated(title="Essays"):
    """A record with a cover and two photographs of its title page."""
    record = Record.objects.create(title=title)
    RecordCover.store(record, "https://covers.example/1.jpg", b"cover")
    for n in range(2):
        page = TitlePageImage(record=record, staged=False)
        page.image.save(f"{record.record_id}-{n}.jpg", ContentFile(b"page"))
    return record


def _files(folder):
    return sorted(path.name for path in folder.rglob("*") if path.is_file())


def _delete_url(record):
    return f"/catalog/delete/{record.record_id}/"


@pytest.mark.django_db
class TestTheAddress:
    def test_a_record_called_delete_opens(self, client):
        record = Record.objects.create(title="Delete")
        assert record.slug == "delete"
        page = client.get(f"/catalog/{record.record_id}/delete/")
        assert page.status_code == 200
        assert page.context["record"] == record

    def test_the_button_posts_to_it(self, staff):
        record = Record.objects.create(title="Essays")
        page = staff.get(f"/catalog/{record.record_id}/essays/")
        assert f'action="{_delete_url(record)}"' in page.content.decode()

    @pytest.mark.parametrize("title", ["Essays", "????"])
    def test_opening_it_deletes_nothing(self, staff, title):
        record = Record.objects.create(title=title)
        assert staff.get(_delete_url(record)).status_code == 405
        assert Record.objects.filter(pk=record.pk).exists()


@pytest.mark.django_db(transaction=True)
class TestWhatGoes:
    def test_the_record_and_its_place_in_the_index(self, staff):
        ensure_fts_table()
        record = Record.objects.create(title="Essays")
        index_record(record)
        assert staff.post(_delete_url(record)).url == "/"
        assert not Record.objects.exists()
        assert list(search_records("essays")) == []

    def test_a_record_in_a_catalog_with_no_index_yet(self, staff):
        """Nothing has searched, added a book or reindexed, so the
        index has not been made."""
        record = Record.objects.create(title="Essays")
        Record.objects.create(title="Other essays")
        with connection.cursor() as cursor:
            cursor.execute(f"DROP TABLE IF EXISTS {FTS_TABLE}")
        assert staff.post(_delete_url(record)).url == "/"
        assert list(Record.objects.values_list("title", flat=True)) == [
            "Other essays"
        ]
        assert [r.title for r in search_records("essays")] == ["Other essays"]

    def test_its_cover_and_photographs(self, staff, images):
        record, other = _illustrated(), _illustrated("Other essays")
        assert len(_files(images)) == 6
        staff.post(_delete_url(record))
        assert not TitlePageImage.objects.filter(record=None).exists()
        kept = _files(images)
        assert len(kept) == 3
        assert all(name.startswith(other.record_id) for name in kept)

    def test_one_deleted_in_the_admin(self, staff, images):
        record = _illustrated()
        staff.post(
            f"/admin/catalog/record/{record.pk}/delete/", {"post": "yes"}
        )
        assert not Record.objects.exists()
        assert _files(images) == []

    def test_several_deleted_in_the_admin(self, staff, images):
        records = [_illustrated(), _illustrated("Other essays")]
        staff.post(
            "/admin/catalog/record/",
            {
                "action": "delete_selected",
                "_selected_action": [record.pk for record in records],
                "post": "yes",
            },
        )
        assert not Record.objects.exists()
        assert _files(images) == []

    def test_nothing_when_the_index_cannot_be_changed(
        self, staff, images, monkeypatch
    ):
        def fail(record_id):
            raise RuntimeError("index")

        record = _illustrated()
        monkeypatch.setattr(views, "remove_from_index", fail)
        with pytest.raises(RuntimeError):
            staff.post(_delete_url(record))
        assert Record.objects.filter(pk=record.pk).exists()
        assert len(_files(images)) == 3

    def test_a_file_that_cannot_be_deleted_does_not_stop_it(
        self, staff, images, monkeypatch
    ):
        def fail(self, name):
            raise OSError("storage is down")

        record = _illustrated()
        monkeypatch.setattr(
            "django.core.files.storage.FileSystemStorage.delete", fail
        )
        assert staff.post(_delete_url(record)).status_code == 302
        assert not Record.objects.exists()
