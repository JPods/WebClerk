"""A rep edits a quote or order as the sales role does (Q742, Q743; Bill, 2026-12-26).

The shipped rep edited both through a copy of 'all' without cost, margin and commission. That list, or one that
points at 'all', becomes the sales role's own edit list on the definition (access.rep_edits_as_sales, which the
shipped files are made with too). A list a company wrote for its reps is left alone and printed, with the command
that adopts the ruling. Which documents a rep changes is not touched: those they are the rep on, and no order that
has an invoice. Safe to run again.
"""
from django.db import migrations

ADOPT = 'python manage.py seed_rep_access --apply gives a rep the sales lists'


def forward(apps, schema_editor):
    from apps.core.services.access import REP_SELLS, clear_cache, rep_edits_as_sales
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__gt='').order_by('parent_model', 'pk'):
        key = s.parent_model.lower()
        held = s.config.get('access') if isinstance(s.config, dict) else None
        if key not in REP_SELLS or not isinstance(held, dict) or not isinstance(held.get('roles'), dict):
            continue
        ruled, left = rep_edits_as_sales(key, held)
        if ruled != held:
            print(f'  core.0120 {key}: a rep edits what sales does')
            Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': ruled})
        if left is not None:
            print(f"  core.0120 {key}: the company's own rep edit list is left alone (Setting {s.pk}); {ADOPT}")
        elif isinstance(held['roles'].get('rep'), dict) and not held['roles']['rep'].get('create'):
            print(f'  core.0120 {key}: a rep makes none here, as the company set it (Setting {s.pk}); {ADOPT}')
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0119_rep_sees_their_documents_and_reports')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
