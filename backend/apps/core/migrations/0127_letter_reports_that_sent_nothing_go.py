"""Four shipped Reports go (Bill, Q837): Order Acknowledgement Email, Invoice Email, Quote Email and PO Email to
Vendor. Each named a template that does not exist, so none could send. The Email reports RPT-INVOICE-EMAIL,
RPT-ORDER-EMAIL and RPT-QUOTE-EMAIL send; a purchase has no email.

One is removed only as it shipped. One a company changed is theirs: it stays, and is printed.
"""
from django.db import migrations

#: {template: (model, name)}
SHIPPED = {
    'order_ack_email': ('order', 'Order Acknowledgement Email'),
    'invoice_email': ('invoice', 'Invoice Email'),
    'quote_email': ('quote', 'Quote Email'),
    'po_email': ('purchase', 'PO Email to Vendor'),
}


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for template, as_shipped in SHIPPED.items():
        for row in list(Report.objects.filter(config__template=template).order_by('pk')):
            if (row.target_model, row.name) == as_shipped and row.config == {'template': template} and not row.content:
                Report.objects.filter(pk=row.pk).delete()
                print(f'  core.0127 Report {row.pk} {row.name}: removed')
            else:
                print(f'  core.0127 Report {row.pk} ({template}): changed by the company, left as it is; it sends nothing')


class Migration(migrations.Migration):
    dependencies = [('core', '0126_automatic_email_by_model')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
