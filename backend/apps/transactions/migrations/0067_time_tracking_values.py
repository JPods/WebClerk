"""Time tracking's stored values as Bill settled them on 2026-12-19.

- Every time item is ``purpose: time-tracking``, paid or unpaid. ``skill_category: time_capture``
  goes; an item with no price says ``service.billing.is_billable: false`` (generally not billed).
- Values are written with "-": skill_category and activity, on items and on actions (Q399).
- The rows a person keeps on My Week are work of any kind: ``ui.timesheet.items`` (item ids)
  becomes ``ui.timesheet.rows``.
- A clock span with no person is given to the first person its action is assigned to, else it would
  show on nobody's clock and nobody's week. One on an action assigned to nobody is left.
"""
from django.db import migrations

WORDS = ('skill_category', 'activity')


def _spell(held: dict) -> bool:
    changed = False
    for key in WORDS:
        value = held.get(key)
        if isinstance(value, str) and '_' in value:
            held[key], changed = value.replace('_', '-'), True
    return changed


def _items(Item):
    for item in Item.objects.filter(config__has_key='service').only('pk', 'purpose', 'price', 'config').iterator():
        service = item.config.get('service')
        if not isinstance(service, dict):
            continue
        changed = False
        if service.get('skill_category') in ('time_capture', 'time-capture'):
            del service['skill_category']
            changed = True
        if item.purpose == 'time-tracking':
            billing = service.setdefault('billing', {})
            if isinstance(billing, dict) and 'is_billable' not in billing:
                price = item.price if isinstance(item.price, dict) else {}
                billing['is_billable'], changed = bool(float(price.get('base') or 0)), True
        if _spell(service) or changed:
            Item.objects.filter(pk=item.pk).update(config=item.config)


def _actions(Action):
    for action in Action.objects.filter(config__has_key='billable').only('pk', 'config').iterator():
        bill = action.config.get('billable')
        if isinstance(bill, dict) and _spell(bill):
            Action.objects.filter(pk=action.pk).update(config=action.config)
    for action in Action.objects.filter(config__has_key='times').only('pk', 'config', 'assigned_to').iterator():
        times = action.config.get('times')
        spans = times.get('entries') if isinstance(times, dict) else None
        lost = [s for s in spans or [] if isinstance(s, dict) and not s.get('who')]
        if not lost:
            continue
        people = action.assigned_to if isinstance(action.assigned_to, list) else []
        first = people[0] if people else None
        person = first.get('id') if isinstance(first, dict) else first
        if not person:
            print(f'  action {action.pk}: {len(lost)} clock span(s) name no person and the action is assigned to nobody')
            continue
        for span in lost:
            span['who'] = int(person)
        Action.objects.filter(pk=action.pk).update(config=action.config)


def _contacts(Contact):
    for contact in Contact.objects.filter(config__ui__has_key='timesheet').only('pk', 'config').iterator():
        sheet = contact.config['ui']['timesheet']
        if not isinstance(sheet, dict) or 'items' not in sheet:
            continue
        ids = sheet.pop('items')
        if isinstance(ids, list) and 'rows' not in sheet:
            sheet['rows'] = [{'item_id': i} for i in ids]
        Contact.objects.filter(pk=contact.pk).update(config=contact.config)


def forward(apps, schema_editor):
    _items(apps.get_model('products', 'Item'))
    _actions(apps.get_model('core', 'Action'))
    _contacts(apps.get_model('core', 'Contact'))


class Migration(migrations.Migration):
    dependencies = [
        ('transactions', '0065_time_entry_item'),
        ('products', '0030_serial_site_geo_access_leaves'),
        ('core', '0091_action_project_lookup'),
    ]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
