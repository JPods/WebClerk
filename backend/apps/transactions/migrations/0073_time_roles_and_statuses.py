from django.db import migrations

# Who may keep time (the lead, 2026-12-22, from Bill's 11-28 rule: "We want people to be able to do
# their job"): all five employee roles view, create and edit time_sheet and time_entry, every row,
# not only their own. Approving is an admin's (time_sheet~approve checks it); deleting stays with
# admin and superuser, and anyone may flag a record with status 'delete' (core 0080). Billed hours
# are locked by the entry's door, not by keeping people out.
#
# The status lists follow revision 6: a sheet is only open (approval is per entry, Q479), and both
# models take the 'delete' flag. Frozen: literals here.

EMPLOYEE_ROLES = ('accounting', 'sales', 'production', 'warehouse', 'support')
MODELS = ('time_sheet', 'time_entry')
FLAG = 'delete'
GONE = {'time_sheet': ('approved',)}
#: A sheet no longer carries an approval; the leaves leave the stored 'all' set.
LOST = {'time_sheet': ('config.approval.by', 'config.approval.dt', 'config.approval.entries')}


def editor():
    return {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': False,
            'edit_scope': {}}


def statuses(model, options):
    if not isinstance(options, list) or not options:
        return options
    value = lambda o: o.get('value') if isinstance(o, dict) else o      # noqa: E731
    kept = [o for o in options if value(o) not in GONE.get(model, ())]
    if FLAG not in [value(o) for o in kept]:
        kept.append({'label': FLAG, 'value': FLAG} if isinstance(kept[0], dict) else FLAG)
    return kept


def ruled(model, config):
    config = dict(config or {})
    access = dict(config.get('access') or {})
    sets = dict(access.get('sets') or {})
    if isinstance(sets.get('all'), list):
        sets['all'] = [leaf for leaf in sets['all'] if leaf not in LOST.get(model, ())]
        access['sets'] = sets
    lost = LOST.get(model, ())
    roles = {role: ({k: ([p for p in v if p not in lost] if k in ('view', 'edit') and isinstance(v, list) else v)
                     for k, v in block.items()} if isinstance(block, dict) else block)
             for role, block in (access.get('roles') or {}).items()}
    roles.update({r: editor() for r in EMPLOYEE_ROLES})
    access['roles'] = roles
    config['access'] = access
    lists = config.get('selectlists')
    if isinstance(lists, dict) and 'status' in lists:
        config['selectlists'] = {**lists, 'status': statuses(model, lists['status'])}
    return config


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=MODELS):
        config = ruled(setting.parent_model, setting.config)
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('transactions', '0072_time_entry_period_and_destination'),
        ('core', '0101_profile_drops_auto_send'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
