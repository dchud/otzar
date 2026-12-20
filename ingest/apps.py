from django.apps import AppConfig


class IngestConfig(AppConfig):
    name = "ingest"

    def ready(self):
        # Registers the login receiver.
        from ingest import phone  # noqa: F401
