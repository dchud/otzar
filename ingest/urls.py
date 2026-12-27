from django.urls import path

from ingest import views

urlpatterns = [
    path("", views.review_queue, name="ingest"),
    path("new/", views.manual_entry, name="manual_entry"),
    path(
        "confirm/<int:scan_id>/<str:key>/",
        views.confirm_candidate,
        name="confirm_candidate",
    ),
    path(
        "source/<int:scan_id>/<str:key>/",
        views.candidate_source,
        name="candidate_source",
    ),
    path("edit/<str:record_id>/", views.edit_record, name="edit_record"),
    path("scan/", views.isbn_scan, name="isbn_scan"),
    path("scan/poll/", views.scan_poll, name="scan_poll"),
    path("isbn-lookup/", views.isbn_lookup_view, name="isbn_lookup"),
    path("search-progress/", views.search_progress, name="search_progress"),
    path("suggest/<str:kind>/", views.suggestions, name="suggestions"),
    path("series/<int:series_id>/", views.series_manage, name="series_manage"),
    path("scan-title/", views.title_page_scan, name="title_page_scan"),
    path("upload-title/", views.title_page_upload, name="title_page_upload"),
    path("title-years/", views.title_page_years, name="title_page_years"),
    path("scan-title/poll/", views.title_page_poll, name="title_page_poll"),
    path("scan-title/<int:scan_id>/ocr/", views.run_ocr, name="run_ocr"),
    path(
        "scan-title/<int:scan_id>/edit/",
        views.edit_title_metadata,
        name="edit_title_metadata",
    ),
    path(
        "scan-title/<int:scan_id>/discard/",
        views.discard_title_scan,
        name="discard_title_scan",
    ),
    path("queue/", views.review_queue, name="review_queue"),
    path(
        "queue/<int:scan_id>/records/",
        views.scan_records,
        name="scan_records",
    ),
    path("discard/<int:scan_id>/", views.discard_scan, name="discard_scan"),
    path("qr/", views.qr_code_view, name="qr_code"),
    path(
        "phone-auth/<str:token>/",
        views.phone_scan_auth,
        name="phone_scan_auth",
    ),
]
