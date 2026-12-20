from django.urls import path, re_path

from catalog import views

app_name = "catalog"

urlpatterns = [
    # Before the record, and not under it: a title can be "Delete", and
    # no record has that for its id.
    path(
        "delete/<str:record_id>/",
        views.delete_record,
        name="delete_record",
    ),
    re_path(
        r"^(?P<record_id>[^/]+)/(?P<slug>[\w-]+)/$",
        views.record_detail,
        name="record_detail",
    ),
    path(
        "<str:record_id>/",
        views.record_detail,
        name="record_detail_no_slug",
    ),
]
