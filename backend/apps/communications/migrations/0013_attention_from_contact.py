from django.db import migrations


# The attention on a phone, email, address, domain or touch is its contact's (Bill, 2026-11-28:
# "a denormalized value from the contact"). No writer kept it: in the demo data 39 of 90 phones
# and 104 of 150 emails had none, and address, domain and touch had no such field (0012).
#   1. every record with a contact takes that contact's attention; one with none keeps what it has;
#   2. the address, domain and touch definitions name the new leaf, so a role's '@all' serves it.

MODELS = ('Phone', 'Email', 'Address', 'Domain', 'Touch')
NEW_LEAF = ('address', 'domain', 'touch')
LEAF = 'attention'


def named(config):
    """The definition's config with `attention` in its 'all' set and a behavior for it."""
    config = dict(config or {})
    access = dict(config.get('access') or {})
    sets = dict(access.get('sets') or {})
    everything = list(sets.get('all') or [])
    if LEAF not in everything:
        sets['all'] = sorted(everything + [LEAF]) if everything == sorted(everything) else everything + [LEAF]
        access['sets'] = sets
        config['access'] = access
    behaviors = dict(config.get('behaviors') or {})
    if LEAF not in behaviors:
        behaviors[LEAF] = {'type': 'readonly', 'label': LEAF}
        config['behaviors'] = behaviors
    return config


def forward(apps, schema_editor):
    Contact = apps.get_model('core', 'Contact')
    names = dict(Contact.objects.values_list('pk', 'attention'))
    for label in MODELS:
        Model = apps.get_model('communications', label)
        rows = Model.objects.exclude(contact_id=None).exclude(contact_id=0)
        for pk, contact_id, attention in rows.values_list('pk', 'contact_id', 'attention'):
            if contact_id not in names:
                continue
            wanted = (names[contact_id] or '')[:100]
            if wanted != (attention or ''):
                Model.objects.filter(pk=pk).update(attention=wanted)
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=NEW_LEAF):
        config = named(setting.config)
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('communications', '0012_attention_on_address_domain_touch'),
        ('core', '0080_employee_roles_do_their_job'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
