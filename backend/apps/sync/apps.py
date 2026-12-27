from django.apps import AppConfig


class SyncConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.sync'

    def ready(self):
        # Import on one route: preview, approve, import as commands on a bundle (plan §17.13).
        from .services import bundle_import
        bundle_import.register()
        from .services import athena_auth
        athena_auth.register()
        from .services import connection_key_commands
        connection_key_commands.register()
        from .behaviours import register_sync
        register_sync()
        from . import checks  # noqa: F401  names the Connections another database owns, at start
