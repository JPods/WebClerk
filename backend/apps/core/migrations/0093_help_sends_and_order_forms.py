"""Two of Bill's answers, 2026-12-18, on a database that already has its Settings and Reports.

Q315: every employee may send from the Help dialog, and reads only what they sent.
Q314: an order's pick form prints what is left to ship, its packing slip what was packed in the
shipment. Only a column still as it shipped changes; one a person relabelled is theirs.
"""
import copy

from django.db import migrations

ROLES = ('accounting', 'sales', 'production', 'warehouse', 'support')
BLOCK = {
    'view': ['id', 'ida', 'dt_created', 'kind', 'status', 'sender', 'sender_contact_id', 'receiver',
             'subject', 'body', 'context'],
    'edit': ['kind', 'status', 'receiver', 'subject', 'body', 'context'],
    'scope': {'sender_contact_id': '$user.contact_id'},
    'edit_scope': {'sender_contact_id': '$user.contact_id'},
    'create': True, 'delete': False,
}
#: {built-in template: {(field, label) as shipped: (field, label)}}
COLUMNS = {
    'pick_list': {('quantity.staged', 'Qty'): ('quantity.remaining', 'Qty')},
    'pick_request': {('quantity.active', 'Requested'): ('quantity.remaining', 'To Pick')},
    'packing_slip': {('quantity.active', 'Qty Shipped'): ('quantity.packed', 'Qty Shipped')},
}


def with_senders(config):
    config = copy.deepcopy(config or {})
    roles = config.setdefault('access', {}).setdefault('roles', {})
    for role in ROLES:
        roles.setdefault(role, copy.deepcopy(BLOCK))
    return config


def with_order_figures(config):
    config = copy.deepcopy(config or {})
    swap = COLUMNS.get(config.get('template'), {})
    for section in (config.get('form') or {}).get('sections') or []:
        for column in (section.get('columns') or []) if section.get('type') == 'line_items' else []:
            new = swap.get((column.get('field'), column.get('label')))
            if new:
                column['field'], column['label'] = new
    return config


def forward(apps, schema_editor):
    Setting, Report = apps.get_model('core', 'Setting'), apps.get_model('core', 'Report')
    for rows, change in ((Setting.objects.filter(purpose='wc:model', parent_model='ai_message'), with_senders),
                         (Report.objects.filter(target_model='order'), with_order_figures)):
        for row in rows:
            config = change(row.config)
            if config != row.config:
                type(row).objects.filter(pk=row.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0092_value_hyphens')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
