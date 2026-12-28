"""Rewrite stored hook points from model.verb_moment to model~verb_moment (Bill, 2026-11-29: "a tilde
joins a model and its verb in everything written"). One form everywhere; the old one is refused.

    manage.py rewrite_hook_points            # report: what would change
    manage.py rewrite_hook_points --apply    # write it

Two places hold points: each Report's config.hooks.point, and the keys of the hook-point registry
(the wc:hook_points Setting's config.points). Nothing else stores one; the shipped bundles carry
none (the registry is seeded by seed_hook_points, in the new form).

A cleared hook's clearance is a hash of its payload, point included: a hook rewritten here needs
clearing again. The report names any cleared hook it would touch.
"""
import getpass

from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Rewrite stored hook points to model~verb_moment (report unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the new spelling.')

    def handle(self, *args, **options):
        from apps.core.models import Report, Setting
        from apps.core.models.log import Log
        from apps.core.services.report_hooks import HOOK_POINTS_PURPOSE, old_form
        apply = options['apply']
        verb = 'Rewrote' if apply else 'Would rewrite'
        reports = []
        for report in Report.objects.filter(config__hooks__has_key='point').order_by('pk'):
            hooks = (report.config or {}).get('hooks') or {}
            new = old_form(hooks.get('point'))
            if new:
                reports.append((report, hooks['point'], new, bool((hooks.get('athena') or {}).get('cleared'))))
        settings = []
        for setting in Setting.objects.filter(purpose=HOOK_POINTS_PURPOSE):
            points = (setting.config or {}).get('points') or {}
            renamed = {k: old_form(k) for k in points if old_form(k)}
            if renamed:
                settings.append((setting, renamed))
        for report, old, new, cleared in reports:
            self.stdout.write(f'{verb} report {report.ida or report.pk}: {old} -> {new}'
                              + ('  (CLEARED: needs clearing again)' if cleared else ''))
        for setting, renamed in settings:
            for old, new in sorted(renamed.items()):
                self.stdout.write(f'{verb} registry point {old} -> {new}')
        if not reports and not settings:
            self.stdout.write('Nothing to rewrite: every stored hook point is in the new form.')
            return
        if not apply:
            self.stdout.write(f'{len(reports)} report(s), {sum(len(r) for _s, r in settings)} registry point(s). '
                              'Run with --apply to write.')
            return
        with transaction.atomic():
            for report, old, new, _cleared in reports:
                config = dict(report.config or {})
                config['hooks'] = {**config['hooks'], 'point': new}
                # A data rewrite, not an edit of the hook: written directly (Report.save gates hook
                # edits to a superuser's own hand), and logged.
                Report.objects.filter(pk=report.pk).update(config=config)
                Log.write('audit', 'hook_point_rewritten', model_name='report', record_id=report.pk, name='rewrite_hook_points',
                          details={'from': old, 'to': new, 'shell_user': getpass.getuser()})
            for setting, renamed in settings:
                config = dict(setting.config or {})
                config['points'] = {renamed.get(k, k): v for k, v in (config.get('points') or {}).items()}
                Setting.objects.filter(pk=setting.pk).update(config=config)
                Log.write('audit', 'hook_points_rewritten', model_name='setting', record_id=setting.pk, name='rewrite_hook_points',
                          details={'renamed': renamed, 'shell_user': getpass.getuser()})
        self.stdout.write(f'{verb} {len(reports)} report(s) and {sum(len(r) for _s, r in settings)} registry point(s).')
