from django.apps import AppConfig


class DocsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.docs'

    def ready(self):
        from .behaviours import register_docs
        register_docs()
