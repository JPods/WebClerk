"""A serial's dates are UTC epoch ms, as every stored dt_ is (Bill, 2026-12-26: "They should be stored UCT dt_").

They were ISO text in warranty (dt_start, dt_end, shelf_life), config (dt_received, dt_shipped) and the facts a claim
and a service keep on their Action (config.serial). A text with a time and no zone was read as UTC, and is here. A
day with no time is 23:59 that day in the company's timezone, the rule for a day a person enters: cover runs to the end
of the day it names. No code wrote one, so a person did. What is no date (other text, or a number too small to be ms,
such as seconds) stops the migration and names its record: a person corrects it."""
from datetime import date, datetime, time, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import migrations


#: March 1973 in ms. A smaller number is seconds, or no date.
SMALLEST = 100_000_000_000


def _company_zone(apps):
    company = apps.get_model('core', 'Setting').objects.filter(purpose='wc:company_profile', is_active=True).first()
    name = (((company.config if company else None) or {}).get('regional') or {}).get('timezone')
    try:
        return ZoneInfo(name) if name else timezone.utc
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f'Company profile regional.timezone {name!r} is not a time zone, and a day with no time is '
                         'read in it. Correct it, then migrate again.') from e


def _ms(value, where, zone):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    wrong = ValueError(f'{where}: {value!r} is not a date. Correct it, then migrate again.')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value != 0 and (value < SMALLEST or value != int(value)):
            raise wrong
        return int(value)
    if not isinstance(value, str):
        raise wrong
    text = value.strip()
    try:
        when = datetime.combine(date.fromisoformat(text), time(23, 59))
    except ValueError:
        try:
            when = datetime.fromisoformat(text)
        except ValueError:
            raise wrong from None
    else:
        when = when.replace(tzinfo=zone())
    ms = int((when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp() * 1000)
    if ms < SMALLEST:
        raise wrong                       # a date before March 1973 is no serial's: a zero or seconds once read as a time
    return ms


def _convert(node, keys, where, zone):
    if not node:
        return
    if not isinstance(node, dict):
        raise ValueError(f'{where}: {node!r:.60} is not an object. Correct it, then migrate again.')
    for key in keys:
        if key in node:
            node[key] = _ms(node[key], f'{where}.{key}', zone)


def to_epoch_ms(apps, schema_editor):
    Serial, Action = apps.get_model('products', 'Serial'), apps.get_model('core', 'Action')
    zone = lru_cache(lambda: _company_zone(apps))        # read only when a day with no time needs it
    for serial in Serial.objects.only('pk', 'warranty', 'config').iterator():
        _convert(serial.warranty, ('dt_start', 'dt_end'), f'Serial {serial.pk} warranty', zone)
        _convert((serial.warranty or {}).get('shelf_life'), ('dt_start', 'dt_end'), f'Serial {serial.pk} warranty.shelf_life', zone)
        _convert(serial.config, ('dt_received', 'dt_shipped'), f'Serial {serial.pk} config', zone)
        Serial.objects.filter(pk=serial.pk).update(warranty=serial.warranty, config=serial.config)
    for action in Action.objects.filter(config__has_key='serial').only('pk', 'config').iterator():
        facts = action.config['serial']
        if not facts:
            continue
        _convert(facts, (), f'Action {action.pk} config.serial', zone)          # an object, or stop by name
        if 'warranty_end' in facts:
            facts['dt_warranty_end'] = facts.pop('warranty_end')
        _convert(facts, ('dt_warranty_end',), f'Action {action.pk} config.serial', zone)
        _convert(facts.get('service'), ('dt',), f'Action {action.pk} config.serial.service', zone)
        Action.objects.filter(pk=action.pk).update(config=action.config)


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0033_dt_completed'),
        ('core', '0112_rep_reads_named_settings'),
    ]

    operations = [migrations.RunPython(to_epoch_ms, migrations.RunPython.noop)]
