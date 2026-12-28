"""Complete the system-administrator confirmations that were sent to agent logins (the lead's ruling,
2026-11-29: each human admin is asked, no agent; Alice and Allie cannot confirm it).

    manage.py close_agent_confirmations            # report
    manage.py close_agent_confirmations --apply --backup FILE    # complete them, each through the save door, with a note
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from apps.core.services import named_backup

NOTE = ('Completed: an agent login cannot confirm the system administrator; each human admin is asked '
        '(system_admin.human_admins, 2026-11-29).')


class Command(BaseCommand):
    help = 'Complete system-administrator confirmations assigned to agent logins (report unless --apply).'

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        from apps.core.models import Action, Contact
        from apps.core.services import system_admin
        from apps.core.services.door import Actor
        from apps.core.services.save import save_record
        agents = set(Contact.objects.filter(role__in=system_admin.AGENT_ROLES).values_list('pk', flat=True))
        rows = [a for a in Action.objects.filter(purpose=system_admin.ACTION_PURPOSE)
                .exclude(status__in=('complete', 'canceled')).order_by('pk')
                if any((x or {}).get('id') in agents for x in (a.assigned_to or []))]
        for a in rows:
            who = ', '.join(str((x or {}).get('email') or (x or {}).get('id')) for x in a.assigned_to or [])
            self.stdout.write(f'Action {a.pk} "{(a.action or {}).get("en", "")}" assigned to {who}')
        if not rows:
            self.stdout.write('None.')
            return
        if not apply:
            self.stdout.write(f'{len(rows)} to complete. Run with --apply --backup <file>.')
            return
        actor = Actor.system(source='close_agent_confirmations')
        for a in rows:
            text = ((a.description or {}).get('en') or '').rstrip()
            save_record(actor, {'status': 'complete', 'description': {'en': f'{text}\n\n{NOTE}'}},
                        model_key='action', record_id=a.pk)
        self.stdout.write(self.style.SUCCESS(f'Completed {len(rows)}.'))
