from django.urls import path

from catalog.search_views import catalog_search, record_preview

urlpatterns = [
    path("search/", catalog_search, name="catalog_search"),
    path(
        "search/preview/<str:record_id>/",
        record_preview,
        name="record_preview",
    ),
]
