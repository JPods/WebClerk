from django.db import migrations


# Bill, 2026-12-10: "When creating an org-type and maybe all record, let's auto populate status
# with 'active'. The user can change it if they like." Each model's definition takes a status in
# config.defaults.fields (readme 106) where it names none; one a company already set is kept.
# A document, a cash record, a serial and a touch are born 'new' ("Change the 'none' guess to
# 'new'"), which joins their status lists. Frozen literal (a migration imports no
# live service code); SHIPPED_STATUS in core/services/defaults.py and the bundles carry the same.
STATUS = {
    "customer": "active",
    "vendor": "active",
    "manufacturer": "active",
    "rep": "active",
    "employee": "active",
    "other_org": "active",
    "contact": "active",
    "item": "active",
    "address": "active",
    "phone": "active",
    "email": "active",
    "domain": "active",
    "project": "active",
    "campaign": "active",
    "warehouse": "active",
    "term": "active",
    "currency": "active",
    "catalog": "active",
    "bill_of_material": "active",
    "action": "open",
    "question_answer": "open",
    "document": "draft",
    "quote": "new",
    "order": "new",
    "invoice": "new",
    "purchase": "new",
    "receipt": "new",
    "workorder": "new",
    "requisition": "new",
    "cash": "new",
    "serial": "new",
    "touch": "new"
}
#: 'new' goes on the status list of each model born with it, first.
NEW = {'value': 'new', 'label': 'New'}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=list(STATUS)):
        config = dict(setting.config or {})
        defaults = dict(config.get('defaults') or {})
        fields = dict(defaults.get('fields') or {})
        if fields.get('status'):
            continue
        fields['status'] = STATUS[setting.parent_model]
        if fields['status'] == 'new':
            lists = dict(config.get('selectlists') or {})
            listed = list(lists.get('status') or [])
            if not any((o.get('value') if isinstance(o, dict) else o) == 'new' for o in listed):
                lists['status'] = [dict(NEW)] + listed
                config['selectlists'] = lists
            # The field's own copy of the list (behaviors.status.options) agrees with it.
            behaviors = dict(config.get('behaviors') or {})
            behaviour = dict(behaviors.get('status') or {})
            options = list(behaviour.get('options') or [])
            if options and not any((o.get('value') if isinstance(o, dict) else o) == 'new' for o in options):
                behaviour['options'] = [dict(NEW)] + options
                behaviors['status'] = behaviour
                config['behaviors'] = behaviors
        defaults['fields'] = fields
        defaults.setdefault('formatting', {})
        config['defaults'] = defaults
        Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0088_contacts_above_transactions_full_contact'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
