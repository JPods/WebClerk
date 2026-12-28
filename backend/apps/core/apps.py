from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"

    def ready(self):
        # Django admin goes through the save and delete doors like every other writer
        # (Bill, 2026-09-22: "everything should flow through this one door including
        # Django admin. No staff backdoor."). Applied to every registered ModelAdmin, so
        # one written later cannot opt out by not knowing about it.
        try:
            from apps.core import admin_door
            admin_door.install()
        except Exception:  # noqa: BLE001 — never block startup
            import logging
            logging.getLogger(__name__).exception('admin door not installed')
        else:
            # Whatever autodiscover registers after this point comes through the wrapped
            # register(), so late registrations are covered too.
            pass

        # Initialize WCAPI registry (safe, no database calls)
        try:
            from apps.core.utils import registry
            registry.refresh_from_settings()
        except Exception:
            pass

        # Lets the sites in INQUIRY_SITES call /wcapi/_inquiry/* cross-origin (and nothing else)
        from .views import inquiry_view  # noqa: F401

        # Positive view/edit lists: refuse a wc:model Setting whose access lists are
        # not all leaves, and clear the access cache on save. No try: a guard that
        # fails to load must stop the server, not leave it unguarded.
        from apps.core.signals.access_signals import register_access_signals
        register_access_signals()
        # A model's calculated fields: commands on its definition (services/calculated.py).
        from apps.core.services import calculated
        calculated.register()
        # One part of a model's layout back to the code's, on its definition (core/layouts).
        from apps.core import layouts
        layouts.register()
        from apps.core.services import parade
        parade.register()
        from apps.core.services import report_parade
        report_parade.register()
        # One person edits a record at a time (services/edit_hold.py).
        from apps.core.services import edit_hold
        edit_hold.register()
        from apps.core.services import action_comment
        action_comment.register()
        from apps.core.services import action_clock
        action_clock.register()
        from apps.core.services import exercise
        exercise.register_exercise_commands()
        from apps.core.services import invitation
        invitation.register()
        # The person behind a background task travels with it: the worker needs this as the web does.
        from apps.core.services import caused_by  # noqa: F401

        # Audit: field-level changes on save, written to the Log (purpose audit)
        try:
            from apps.core.signals.audit_signals import register_audit_signals
            register_audit_signals()
        except Exception:
            pass


        # Every installation has a WCHQ connection record. It may be unused, or set
        # to manual transport, but a missing record is a fault — hook review and
        # support escalation both travel that road.
        try:
            from django.core.checks import Warning as CheckWarning, register

            @register('wchq')
            def _wchq_connection_exists(app_configs, **kwargs):
                from django.db import connection as db
                try:
                    if 'connections' not in db.introspection.table_names():
                        return []
                    from apps.sync.models.connection import Connection
                    if Connection.objects.filter(ida='wchq-conn-upstream', is_active=True).exists():
                        return []
                except Exception:
                    return []
                return [CheckWarning(
                    'No wchq-conn-upstream Connection record.',
                    hint='Run: python manage.py seed_connections --only wchq-conn-upstream',
                    id='wchq.W001',
                )]
        except Exception:
            pass
