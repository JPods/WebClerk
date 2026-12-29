"""Four shipped Reports go (Bill, Q837): Order Acknowledgement Email, Invoice Email, Quote Email and PO Email to
Vendor. Each named a template that does not exist, so none could send. The Email reports RPT-INVOICE-EMAIL,
RPT-ORDER-EMAIL and RPT-QUOTE-EMAIL send; a purchase has no email.

One is removed only as it shipped, in every field a person can set. One a company changed is theirs: it stays, and is
printed with what differs.
"""
from django.db import migrations

#: {template: (model, name, description)}
SHIPPED = {
    'order_ack_email': ('order', 'Order Acknowledgement Email', 'Email confirmation sent to customer on order entry'),
    'invoice_email': ('invoice', 'Invoice Email', 'Email invoice to customer with PDF attachment'),
    'quote_email': ('quote', 'Quote Email', 'Email quote to customer for review'),
    'po_email': ('purchase', 'PO Email to Vendor', 'Email PO to vendor with PDF attachment'),
}
#: What the four shipped alike. Not compared: ida and uuid, which say which record it is, and refs and metadata, which
#: WebClerk keeps itself.
ALIKE = {'output_type': 'email', 'category': 'letter', 'role_required': '', 'sort_order': 10, 'editor_type': 'plain',
         'is_active': True, 'explanation': '', 'content': '', 'record_id': '', 'paths': {}}


def changed(row, template):
    """The fields of this Report that are not as it shipped."""
    model, name, description = SHIPPED[template]
    shipped = {**ALIKE, 'target_model': model, 'name': name, 'description': description, 'config': {'template': template}}
    differ = [field for field, value in shipped.items()
              if getattr(row, field) != value and (getattr(row, field) or value)]     # null and blank are both nothing
    return differ + [f'prefs.{key}' for key in ('pinned', 'tags', 'search', 'userdefined') if (row.prefs or {}).get(key)]


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for template in SHIPPED:
        for row in list(Report.objects.filter(config__template=template).order_by('pk')):
            differ = changed(row, template)
            if not differ:
                Report.objects.filter(pk=row.pk).delete()
                print(f'  core.0127 Report {row.pk} {row.name}: removed')
            else:
                print(f'  core.0127 Report {row.pk} ({template}): changed by the company ({", ".join(differ)}), left as it is; '
                      'it sends nothing')


class Migration(migrations.Migration):
    dependencies = [('core', '0126_automatic_email_by_model')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
