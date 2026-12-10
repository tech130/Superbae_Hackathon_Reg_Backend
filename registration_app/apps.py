from django.apps import AppConfig


class RegistrationAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'registration_app'

    def ready(self):
        # Registers the Google Sheet backup receivers.
        from registration_app import signals  # noqa: F401
        # Surfaces misconfiguration (SQLite in production, placeholder SECRET_KEY) in the logs.
        from registration_app import checks  # noqa: F401
