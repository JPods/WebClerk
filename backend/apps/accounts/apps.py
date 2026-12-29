from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.accounts'

    def ready(self):
        from .behaviours import register_accounts
        register_accounts()
        # A balanced manual journal entry, and its reversal (services/manual_entry.py).
        from .services import manual_entry
        manual_entry.register()
