from django.apps import AppConfig


class SupportConfig(AppConfig):
    name = "apps.support"
    verbose_name = "Support"

    def ready(self):
        from .behaviours import register_support
        register_support()
        try:
            from .signals import register_action_signals
            register_action_signals()
        except Exception:
            # Avoid startup errors if Action model not ready
            pass
