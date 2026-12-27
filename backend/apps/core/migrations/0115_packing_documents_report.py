"""An installation that already has its reports gets the invoice's Packing Documents (Q727): the boxes of an
invoice made by packing, and a slip for each. One that has it keeps its own. Frozen: the row is a literal here,
as init-bundle.json ships it.
"""
import copy
import time

from django.db import migrations

REPORT = {'ida': 'RPT-INVOICE-PACKING',
 'uuid': '5b0f6f0a-7a52-4c0e-9f0e-0b1f4e2c7d27',
 'name': 'Packing Documents',
 'description': "The shipment's boxes, then a packing slip for each box; no prices",
 'target_model': 'invoice',
 'record_id': '',
 'output_type': 'print',
 'category': 'operations',
 'role_required': '',
 'sort_order': 30,
 'explanation': 'Prints an invoice made by packing: the list of its boxes, then one slip a box, with a blank space for the '
                "carrier's label.",
 'paths': {},
 'config': {'form': {'model': 'invoice',
                     'paper': 'letter',
                     'title': 'Packing Documents',
                     'sections': [{'logo': True, 'type': 'company_header', 'show_address': True, 'show_contact': True},
                                  {'type': 'address_blocks',
                                   'columns': [{'title': 'Ship To',
                                                'fields': [{'field': 'addresses.ship_to.company', 'label': 'Company'},
                                                           {'field': 'addresses.ship_to.attention', 'label': 'Attn'},
                                                           {'field': 'addresses.ship_to.full_address', 'label': 'Address'}]},
                                               {'title': 'Shipment',
                                                'fields': [{'field': 'ida', 'label': 'Invoice #'},
                                                           {'field': 'shipping.carrier', 'label': 'Carrier'},
                                                           {'field': 'shipping.service', 'label': 'Service'},
                                                           {'field': 'shipping.dt_shipped', 'label': 'Shipped', 'format': 'date'},
                                                           {'field': 'shipping.package_count', 'label': 'Boxes'}]}]},
                                  {'type': 'packages', 'label_area': True}]},
            'template': 'packing_slip',
            'hide_prices': True,
            'document_type': 'packing_documents'},
 'editor_type': 'plain',
 'content': ''}


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    # A new database has no reports yet: the package brings them, this one among them.
    if not Report.objects.exists() or Report.objects.filter(ida=REPORT['ida']).exists():
        return
    now = int(time.time() * 1000)                                  # UTC epoch ms
    Report.objects.create(**copy.deepcopy(REPORT), is_active=True, dt_created=now, dt_modified=now)


class Migration(migrations.Migration):
    dependencies = [('core', '0114_what_we_pay_a_carrier_is_a_cost')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
