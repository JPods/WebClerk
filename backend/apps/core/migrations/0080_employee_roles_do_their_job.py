from django.db import migrations


# Bill, 2026-11-28: "We want people to be able to do their job. If we are too restrictive, all
# barriers will be removed and users will make everyone an admin. In wc2 most companies made
# everyone an admin." What the employee roles below admin may do, by group:
#
#   transactions, products, orgs (not employee), contact, docs, communications, action
#                                         every employee views and edits
#   accounts                              every employee views; accounting edits
#   pending, report, lesson               every employee views; admin and superuser edit
#   employee, sync                        admin and superuser only
#   setting                               every login views; a superuser edits (unchanged, in code)
#   log                                   unchanged (Bill, 2026-10-28: staff read, and write their own rows)
#
# Delete stays with admin and superuser on every model; an employee who can edit can create.
# Anyone may flag a record for deletion: 'delete' joins every status list. Portal roles, rep and
# agent keep their blocks. The books are protected by the door (journalized records, system
# dates, ids), not by keeping staff out of the screens.

EMPLOYEE_ROLES = ('accounting', 'sales', 'production', 'warehouse', 'support')

EDIT_ALL = (
    # transactions
    'cash', 'invoice', 'invoice_line', 'order', 'order_line', 'project', 'purchase',
    'purchase_line', 'quote', 'quote_line', 'receipt', 'receipt_line', 'requisition',
    'requisition_line', 'statement_line', 'workorder', 'workorder_line',
    # products
    'bill_of_material', 'catalog', 'catalog_line', 'inventory_adjustment_run', 'inventory_layer',
    'inventory_metrics_snapshot', 'item', 'item_usage', 'item_xref', 'serial', 'specification',
    'variant', 'warehouse',
    # orgs, except employee
    'customer', 'manufacturer', 'other_org', 'rep', 'vendor',
    # core
    'contact', 'action',
    # docs
    'document', 'linkage', 'question_answer', 'tag',
    # communications
    'address', 'domain', 'email', 'phone', 'touch',
)
ACCOUNTS = ('audit', 'currency', 'gl_account', 'gl_journal', 'journal_batch', 'ledger',
            'tax_jurisdiction', 'term')
VIEW_ONLY = ('pending', 'report', 'lesson')
ADMIN_ONLY = ('employee', 'connection', 'sync_bundle')
FLAG = 'delete'


def editor():
    return {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': False,
            'edit_scope': {}}


def reader():
    return {'view': ['@all'], 'edit': [], 'scope': {}, 'create': False, 'delete': False,
            'edit_scope': {}}


def employee_blocks(model):
    """{role: block} for the employee roles on this model; None = leave the model as it is."""
    if model in EDIT_ALL:
        return {r: editor() for r in EMPLOYEE_ROLES}
    if model in ACCOUNTS:
        return {r: (editor() if r == 'accounting' else reader()) for r in EMPLOYEE_ROLES}
    if model in VIEW_ONLY:
        return {r: reader() for r in EMPLOYEE_ROLES}
    if model in ADMIN_ONLY:
        return {}
    return None


def with_flag(options):
    """A status list with 'delete' on it, in the list's own form (strings or {label, value})."""
    if not isinstance(options, list) or not options:
        return options
    values = [o.get('value') if isinstance(o, dict) else o for o in options]
    if FLAG in values:
        return options
    return options + [{'label': FLAG, 'value': FLAG} if isinstance(options[0], dict) else FLAG]


def ruled(model, config):
    config = dict(config or {})
    blocks = employee_blocks(model)
    if blocks is not None:
        access = dict(config.get('access') or {})
        roles = {r: b for r, b in (access.get('roles') or {}).items() if r not in EMPLOYEE_ROLES}
        roles.update(blocks)
        access['roles'] = roles
        config['access'] = access
    lists = config.get('selectlists')
    if isinstance(lists, dict) and 'status' in lists:
        config['selectlists'] = {**lists, 'status': with_flag(lists['status'])}
    return config


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model'):
        config = ruled(setting.parent_model, setting.config)
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0079_staff_read_access'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
