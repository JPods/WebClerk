"""Every field a print form names is one its record has (Bill's lead, 2026-12-20).

Ship To and Bill To printed without an address and the Cash Receipt without its amount: the forms
named config.ship_to.*, address_full, totals.total and others that no record a browser reads carries.
A document's parties are its addresses, emails and phones blocks (common/schemas/aspects.DOCUMENT_PARTIES);
cash keeps amount, method and reference_number as columns and its party's details in company.

respell() renames what has a true name and takes out what the model does not record at all (a quote's
project, an item's weight): a label with nothing beside it reads as a blank to fill. Any other field,
label or section of a form is kept. It also converted the shipped bundles; the seeds say the same, and
tests/test_print_forms_name_served_fields.py holds all three to the models.
"""
import copy

from django.db import migrations

#: The value for a name the model has no field for: the form drops it.
GONE = None


def _document(party):
    """{the name a form used: the field the document has}; party is its counterparty's block."""
    street = 'addresses.ship_to.full_address'
    return {
        'customer_id': 'customer',
        'address_full': f'addresses.{party}.full_address',
        'email': f'emails.{party}.email',
        'phone': f'phones.{party}.number',
        'config.ship_to.company': 'addresses.ship_to.company',
        'config.ship_to.attention': 'addresses.ship_to.attention',
        'config.ship_to.address': street, 'config.ship_to.address1': street,
        'config.ship_to.address_full': street,
        'config.ship_to.phone': 'phones.ship_to.number',
        'config.ship_via': 'ship_via',
        'config.ship_date': 'dt_needed',
        'comments.shipping': 'addresses.ship_to.instructions',
    }


SALE = _document('bill_to')
AGING = 'financial.customer.aging.'
FIELDS = {
    'order': SALE,
    'invoice': {**SALE, 'dt_invoiced': 'dt_created', 'config.cust_po_num': GONE},
    'quote': {**SALE, 'config.valid_until': 'dt_due', 'config.salesperson': 'attention_rep',
              'config.project_name': GONE, 'config.requested_by': GONE},
    'workorder': {**SALE, 'config.priority': 'priority', 'config.deadline': 'dt_needed',
                  'description': GONE, 'totals.materials': GONE, 'totals.labor': GONE},
    'purchase': {**_document('vendor'), 'vendor.name': 'company',
                 'vendor.attention': 'addresses.vendor.attention',
                 'vendor.address_full': 'addresses.vendor.full_address'},
    'cash': {'attention': 'company.attention', 'address_full': 'company.full_address',
             'email': 'company.email', 'phone': 'company.phone', 'customer_id': 'customer',
             'config.cash_method': 'method', 'config.reference': 'reference_number',
             'config.check_number': 'reference_number', 'config.applied_to': 'invoice',
             'totals.amount': 'amount', 'totals.total': 'amount'},
    'requisition': {'company': GONE, 'totals.total': GONE},
    'customer': {'aging.current': AGING + 'future', 'aging.past_1_30': AGING + 'period_1',
                 'aging.past_31_60': AGING + 'period_2', 'aging.past_61': AGING + 'period_3',
                 'aging.balance_due': 'financial.customer.balances.due', 'rep': 'attention_rep'},
    'item': {'ida_item': 'ida', 'sell.price': 'price.retail', 'long_description': GONE,
             'config.weight': GONE, 'config.dimensions': GONE},
}
#: A line's own fields, the same on every document.
LINE = {'item.uom': 'item.unit_measure', 'item.category': 'line_type', 'item.bin': GONE}

#: Cash has no lines: its list is one row a cash record.
CASH_COLUMNS = [
    {'field': 'ida', 'label': 'Entry #', 'align': 'left', 'width': '14%'},
    {'field': 'dt_created', 'label': 'Date', 'align': 'left', 'width': '14%', 'format': 'date'},
    {'field': 'company', 'label': 'Company', 'align': 'left', 'width': '32%'},
    {'field': 'method', 'label': 'Method', 'align': 'left', 'width': '12%'},
    {'field': 'reference_number', 'label': 'Reference', 'align': 'left', 'width': '14%'},
    {'field': 'amount', 'label': 'Amount', 'format': 'currency', 'align': 'right'},
]


def _renamed(entries, names):
    """A section's fields with their true names, without those the model has no field for."""
    out = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get('field') in names:
            if names[entry['field']] is GONE:
                continue
            entry = {**entry, 'field': names[entry['field']]}
        out.append(entry)
    return out


def _by_line(section):
    return section.get('type') == 'data_table' and any(
        str(c.get('field', '')).startswith('item.') for c in section.get('columns') or [])


def respell(target_model, config):
    """The report's config, its form naming the fields a target_model record has."""
    names = FIELDS.get(target_model)
    if not names or not isinstance(config, dict) or not (config.get('form') or {}).get('sections'):
        return config
    config = copy.deepcopy(config)
    form, sections = config['form'], []
    cash_list = target_model == 'cash' and any(_by_line(s) for s in form['sections'])
    for section in form['sections']:
        kind = section.get('type')
        if cash_list and kind in ('meta_row', 'totals', 'footer'):
            continue                                    # one record's figures; the table has them all
        if _by_line(section):
            if target_model == 'cash':
                section['columns'] = copy.deepcopy(CASH_COLUMNS)
            else:                                       # a document's lines, not a list of documents
                kind = section['type'] = 'line_items'
                section['show_footer_totals'] = section.pop('grand_totals', False)
        if kind == 'line_items':
            section['columns'] = _renamed(section['columns'], LINE)
        elif kind == 'address_blocks':
            for column in section['columns']:
                column['fields'] = _renamed(column['fields'], names)
        elif kind == 'data_table':
            if not any(s.get('type') == 'address_blocks' for s in form['sections']):
                section['columns'] = _renamed(section['columns'], names)      # else its rows are other records
                if section.get('group_by') in names:
                    section['group_by'] = names[section['group_by']]
        elif kind == 'conditions':
            if 'field' in section and 'source' not in section:
                section['source'] = section.pop('field')                      # the only key it is read from
        elif kind == 'comments':
            section['source'] = names.get(section['source'], section['source'])
        for key in ('fields', 'rows'):
            if section.get(key):
                section[key] = _renamed(section[key], names)
                if not section[key]:
                    break
        else:
            sections.append(section)
    form['sections'] = sections
    return config


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for report in Report.objects.filter(target_model__in=list(FIELDS)):
        config = respell(report.target_model, report.config)
        if config != report.config:
            Report.objects.filter(pk=report.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0093_help_sends_and_order_forms')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
