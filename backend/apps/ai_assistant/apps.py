from django.apps import AppConfig


class AiAssistantConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.ai_assistant"
    label = "ai_assistant"
    verbose_name = "AI Assistant"

    def ready(self):
        from . import behaviours
        behaviours.register_all()
        from .services import data_cleanup
        data_cleanup.register()
