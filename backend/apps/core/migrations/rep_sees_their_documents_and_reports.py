"""What a rep sees: their documents, and the reports they may print (Q732 and Q626; 2026-12-26).

Documents: a rep saw a quote, order or invoice when they were the rep on it AND on its customer; now on
it OR on its customer. What a rep may change stays as it was, on both, and is written out beside it.
Reports: no role block on the Report definition, or one that names no scope (which grants no row), meant
a rep's menu could not ask which reports there are; it is given the block that ships, view only. Which
reports is the company profile's config.reports.rep_single_record (services/report_access.py).

Only the rule as it shipped is changed: a scope a company wrote for itself is left alone, and printed.
Frozen: the scopes and the block are literals here.
"""
from django.db import migrations

ON_BOTH = {'rep_id__in': '$user.org_ids.rep', 'customer__rep_id__in': '$user.org_ids.rep'}
ON_EITHER = {'OR': [{'rep_id__in': '$user.org_ids.rep'}, {'customer__rep_id__in': '$user.org_ids.rep'}]}
REPORT_BLOCK = {'view': ['@all'], 'edit': [], 'scope': {}, 'edit_scope': {}, 'create': False, 'delete': False}


def _roles(config):
    access = config.get('access')
    roles = access.get('roles') if isinstance(access, dict) else None
    return roles if isinstance(roles, dict) else None


def _with_rep(config, block):
    return {**config, 'access': {**config['access'], 'roles': {**_roles(config), 'rep': block}}}


def rep_sees_documents(config):
    """A quote, order or invoice definition's config with the rep's scope widened; unchanged when the
    rep's scope is not the one that shipped."""
    held = (_roles(config) or {}).get('rep')
    if not isinstance(held, dict) or held.get('scope') != ON_BOTH:
        return config
    return _with_rep(config, {**held, 'scope': ON_EITHER, 'edit_scope': held.get('edit_scope') or ON_BOTH})


def rep_lists_reports(config):
    """A Report definition's config with the rep's block; unchanged when it has no roles, or its own block."""
    roles = _roles(config)
    if roles is None or (isinstance(roles.get('rep'), dict) and 'scope' in roles['rep']):
        return config
    return _with_rep(config, REPORT_BLOCK)


STEPS = {'quote': rep_sees_documents, 'order': rep_sees_documents, 'invoice': rep_sees_documents,
         'report': rep_lists_reports}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model'):
        key = (s.parent_model or '').lower()
        if key not in STEPS or not isinstance(s.config, dict):
            continue
        config = STEPS[key](s.config)
        if config != s.config:
            print(f'  core {key}: the rep block is brought to the shipped rule')
            Setting.objects.filter(pk=s.pk).update(config=config)
        elif (_roles(s.config) or {}).get('rep'):
            held = _roles(s.config)['rep']
            if (held.get('scope') if isinstance(held, dict) else held) not in (ON_EITHER, {}):
                print(f"  core {key}: the company's own rep scope is left alone (Setting {s.pk})")
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0112_rep_reads_named_settings')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
