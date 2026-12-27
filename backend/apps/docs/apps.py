from django.apps import AppConfig


class DocsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.docs'

    def ready(self):
        from .behaviours import register_docs
        register_docs()
        from .services import document_commands
        document_commands.register()
        from apps.docs.services import question_commands
        question_commands.register()
        from apps.docs.services import checklists
        checklists.register()
        from apps.docs.services import share_links
        share_links.register()
