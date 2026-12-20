from django.apps import AppConfig
from django.contrib.admin import apps as admin_apps


class OtzarConfig(AppConfig):
    name = "otzar"

    def ready(self):
        # Registers the system checks.
        from otzar import checks  # noqa: F401


class OtzarAdminConfig(admin_apps.AdminConfig):
    # Named in INSTALLED_APPS by its path, so that "otzar" there still
    # finds OtzarConfig.
    default = False
    default_site = "otzar.staff.AdminSite"
