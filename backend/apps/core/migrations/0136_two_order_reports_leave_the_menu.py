"""Split by Vendor and Commission Invoice leave the order's Report menu (Bill, 2027-01-01). No code runs what they
name: each was offered, and printed the order. The server functions stay (services/fulfillment/fulfillment_split.py),
and a new database is no longer given the two (init-bundle.json, demo-bundle.json).

A row is switched off, not deleted, and only as it shipped, in every field a person can set. One a company changed is
theirs: it stays on, and is printed with what differs. metadata.off_menu_by marks the rows this switched off, so
going back switches on those and no other. Frozen: the rows are literals here.
"""
from django.db import migrations

MARK = 'core.0136'
#: {uuid: what it shipped with}. config.confirm was confirm_message, beside a function_path, in the earlier packages,
#: and an installation's conform dropped either: any of these, and params always.
SHIPPED = {
    '84b67576-3032-493b-8627-2f709802e002': {
        'ida': 'RPT-ORDER-SPLIT-VENDOR', 'name': 'Split by Vendor', 'sort_order': 50,
        'description': 'Split order lines into separate orders by vendor. Lines with no vendor stay in the original order.',
        'explanation': 'Business function — splits a multi-vendor order into separate purchase orders, one per vendor. '
                       'Config holds splitting rules and field mappings. Triggered from the order detail page.',
        'config': {'params': {'order_id': '_record_id'},
                   'confirm': 'Split this order into separate orders by vendor?',
                   'confirm_message': 'Split this order into separate orders by vendor?',
                   'function_path': 'apps.transactions.services.split_by_vendor.split_order_by_vendor'}},
    '5416d5d2-7233-4659-bc2e-ad3906ffca64': {
        'ida': 'RPT-ORDER-COMMISSION-INVOICE', 'name': 'Commission Invoice', 'sort_order': 51,
        'description': 'Create commission invoice to manufacturer after fulfillment. Manufacturer becomes the customer '
                       'on the invoice.',
        'explanation': 'Business function — generates commission invoices from order data. Config holds commission '
                       'calculation rules, rep assignment logic, and output invoice template. Triggered from the order '
                       'detail page.',
        'config': {'params': {'order_id': '_record_id'},
                   'confirm': 'Create commission invoice for this order?',
                   'confirm_message': 'Create commission invoice for this order?',
                   'function_path': 'apps.transactions.services.split_by_vendor.create_commission_invoice'}},
}
ALIKE = {'target_model': 'order', 'output_type': 'json', 'category': 'function', 'role_required': '', 'record_id': '',
         'editor_type': 'plain', 'content': '', 'paths': {}}


def changed(row, shipped):
    """The fields of this Report that are not as it shipped."""
    differ = [field for field, value in {**ALIKE, **shipped}.items() if field != 'config'
              and getattr(row, field) != value and (getattr(row, field) or value)]      # null and blank are both nothing
    config = row.config or {}
    if 'params' not in config or any(shipped['config'].get(key) != value for key, value in config.items()):
        differ.append('config')
    return differ + [f'prefs.{key}' for key in ('pinned', 'tags', 'search', 'userdefined') if (row.prefs or {}).get(key)]


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for uuid, shipped in SHIPPED.items():
        for row in Report.objects.filter(uuid=uuid, is_active=True):
            differ = changed(row, shipped)
            if differ:
                print(f'  core.0136 Report {row.pk} {row.name}: changed by the company ({", ".join(differ)}), left on '
                      'the menu; it runs nothing')
                continue
            Report.objects.filter(pk=row.pk).update(is_active=False, metadata={**(row.metadata or {}), 'off_menu_by': MARK})
            print(f'  core.0136 Report {row.pk} {row.name}: off the menu')


def backward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for row in Report.objects.filter(uuid__in=SHIPPED, metadata__off_menu_by=MARK):
        metadata = {key: value for key, value in row.metadata.items() if key != 'off_menu_by'}
        Report.objects.filter(pk=row.pk).update(is_active=True, metadata=metadata)


class Migration(migrations.Migration):
    dependencies = [('core', '0135_the_touch_list_shows_who_and_when')]
    operations = [migrations.RunPython(forward, backward)]
