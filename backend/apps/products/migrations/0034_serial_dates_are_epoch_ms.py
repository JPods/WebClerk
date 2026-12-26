"""A serial's dates are UTC epoch ms, as every stored dt_ is (Bill, 2026-12-26: "They should be stored UCT dt_").

They were ISO text in warranty (dt_start, dt_end, shelf_life), config (dt_received, dt_shipped) and the facts a claim
and a service keep on their Action (config.serial). A text with no zone was read as UTC, and is here. A text that is
no date stops the migration and names its record: a person corrects it."""
from datetime import datetime, timezone

from django.db import migrations


def _ms(value, where):
    if not isinstance(value, str):
        return value
    if not value.strip():
        return None
    try:
        when = datetime.fromisoformat(value.strip())
    except ValueError as e:
        raise ValueError(f'{where}: {value!r} is not a date. Correct it, then migrate again.') from e
    return int((when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp() * 1000)


def _convert(node, keys, where):
    if isinstance(node, dict):
        for key in keys:
            if key in node:
                node[key] = _ms(node[key], f'{where}.{key}')


def to_epoch_ms(apps, schema_editor):
    Serial, Action = apps.get_model('products', 'Serial'), apps.get_model('core', 'Action')
    for serial in Serial.objects.only('pk', 'warranty', 'config').iterator():
        warranty = serial.warranty if isinstance(serial.warranty, dict) else {}
        _convert(warranty, ('dt_start', 'dt_end'), f'Serial {serial.pk} warranty')
        _convert(warranty.get('shelf_life'), ('dt_start', 'dt_end'), f'Serial {serial.pk} warranty.shelf_life')
        _convert(serial.config, ('dt_received', 'dt_shipped'), f'Serial {serial.pk} config')
        Serial.objects.filter(pk=serial.pk).update(warranty=serial.warranty, config=serial.config)
    for action in Action.objects.filter(config__has_key='serial').only('pk', 'config').iterator():
        facts = action.config['serial']
        if 'warranty_end' in facts:
            facts['dt_warranty_end'] = facts.pop('warranty_end')
        _convert(facts, ('dt_warranty_end',), f'Action {action.pk} config.serial')
        _convert(facts.get('service'), ('dt',), f'Action {action.pk} config.serial.service')
        Action.objects.filter(pk=action.pk).update(config=action.config)


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0033_dt_completed'),
        ('core', '0112_rep_reads_named_settings'),
    ]

    operations = [migrations.RunPython(to_epoch_ms, migrations.RunPython.noop)]
