from django.urls import path

from catalog.browse_views import browse_index, browse_list, browse_preview

urlpatterns = [
    path("", browse_index, name="browse-index"),
    path("<slug:key>/", browse_list, name="browse-list"),
    path("<slug:key>/preview/", browse_preview, name="browse-preview"),
]
