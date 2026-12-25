from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security)
def check_site_password(app_configs, **kwargs):
    """Warn when a production configuration leaves the site open.

    A warning rather than an error: a public catalog is a legitimate
    configuration, but it should be a deliberate one.
    """
    if settings.DEBUG or settings.SITE_PASSWORD:
        return []
    return [
        Warning(
            "SITE_PASSWORD is empty and DEBUG is false, so every page "
            "and both login forms are open to anyone.",
            hint="Set SITE_PASSWORD in the environment, unless the "
            "catalog is meant to be public.",
            id="otzar.W001",
        )
    ]


# Each scheduled job that reports to a check service, the setting that
# holds its check URL, and the id of the warning given when it is empty.
PINGED_JOBS = (
    ("BACKUP_PING_URL", "the daily snapshot and replica test", "otzar.W002"),
    ("STAGING_SWEEP_PING_URL", "the daily staging sweep", "otzar.W003"),
)


@register()
def check_ping_urls(app_configs, **kwargs):
    """Warn when a production configuration tells nobody about a failed
    scheduled job.

    Without its check URL, a failed run is recorded only in the
    instance's journal, which nobody reads unless something else has
    already gone wrong.
    """
    if settings.DEBUG:
        return []
    return [
        Warning(
            f"{name} is empty and DEBUG is false, so a failure of {job} "
            "is recorded only in the instance's journal.",
            hint=f"Set it with: just env-set {name}",
            id=check_id,
        )
        for name, job, check_id in PINGED_JOBS
        if not getattr(settings, name)
    ]
