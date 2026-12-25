import logging

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path

from catalog.search_views import catalog_search
from otzar.views import LogoutView, robots_txt

logger = logging.getLogger(__name__)


def health_check(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return JsonResponse({"status": "ok"})
    except Exception:
        # Any failure means unhealthy. The error's text can name
        # database files and settings, so it goes to the log, and the
        # answer, which anyone can request, says only that it failed.
        logger.exception("health check: the database query failed")
        return JsonResponse({"status": "error"}, status=503)


urlpatterns = [
    path("health/", health_check, name="health_check"),
    path("robots.txt", robots_txt, name="robots_txt"),
    path("", catalog_search, name="home"),
    path("admin/", admin.site.urls),
    # Login, logout and password change. django.contrib.auth.urls also
    # mounts the password reset views, and password reset sends email,
    # which is not configured: the form would accept an address and then
    # fail. An administrator resets a forgotten password through the
    # admin. Password change stays because the admin's own change page
    # requires staff status, which cataloging does not.
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(),
        name="login",
    ),
    path(
        "accounts/logout/",
        LogoutView.as_view(),
        name="logout",
    ),
    path(
        "accounts/password_change/",
        auth_views.PasswordChangeView.as_view(),
        name="password_change",
    ),
    path(
        "accounts/password_change/done/",
        auth_views.PasswordChangeDoneView.as_view(),
        name="password_change_done",
    ),
    path("catalog/", include("catalog.urls")),
    path("ingest/", include("ingest.urls")),
    path("", include("catalog.search_urls")),
    path("browse/", include("catalog.browse_urls")),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL, document_root=settings.MEDIA_ROOT
    )
