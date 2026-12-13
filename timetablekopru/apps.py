from django.apps import AppConfig


class TimetablekopruConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "timetablekopru"
    verbose_name = "FET Haftalık Program"

    def ready(self):
        from .services import kural_izleme
        kural_izleme.baglan()
