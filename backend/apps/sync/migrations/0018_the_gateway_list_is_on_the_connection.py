"""The Setting wc:cash_gateway goes: what it held is on the Spreedly Connection, the one doorway to the payment service
(Bill, 2026-12-27). Its config.gateway (the accounts money is taken into by hand), currency and token_rule move to
the same names in the Connection's config, as the company has them, and the Setting is deleted. Its purpose leaves the
list a Setting's purpose is chosen from.

Which Connection: the one whose config.provider is spreedly; of several, the one in use. Where there is none, the draft
conn-pay-spreedly is made to hold them, as seed_connections makes it: no keys, in test mode. It names no database as its
owner (sync/models/connection.py: a migration never does), so the first time it is used a person sets its status to
paused, then active, as its Keys screen says.

Not carried: test_mode (the Connection's own decides, as before) and an entry's connection_id, which nothing has followed
since Q748; where one named a Connection, that is printed.

It stops, with nothing changed and saying why, where it would have to guess or lose something: several Spreedly
Connections and not one in use, two such Settings that differ, a leaf of the Setting it does not know, or a Connection
that already holds something else. A second run finds nothing. Backwards the Setting is not made again.
"""
import time
import uuid

from django.db import migrations

PURPOSE = 'wc:cash_gateway'
MOVES = ('gateway', 'currency', 'token_rule')
IDA = 'conn-pay-spreedly'
COMMENT = ('Card payments, through your own Spreedly account. Get your keys at spreedly.com and enter them with Workflow > '
           'Keys: Client ID is the Spreedly environment key, Client secret is the Spreedly access secret, Token is the '
           'token of the gateway you added at Spreedly (Stripe, PayPal, your bank), Signing key is the environment signing '
           'secret, without which the events Spreedly sends are refused. Then set status to active. Leave '
           'settings.test_mode on while the gateway token is a test gateway. WebClerk never holds a card number: Spreedly '
           'takes the card and gives back a reference.')


def _stop(why):
    raise RuntimeError(f'sync.0018: nothing was changed. {why} Then run manage.py migrate again.')


def _held(setting):
    """What this Setting holds that moves, and the Connections its entries named."""
    config = setting.config if isinstance(setting.config, dict) else {}
    unknown = sorted(set(config) - {*MOVES, 'test_mode'})
    if unknown:
        _stop(f'Setting {setting.pk} ({PURPOSE}) holds leaves this step does not know: {", ".join(unknown)}. Note what they '
              'say and take them out of its config.')
    moves, named = {name: config[name] for name in MOVES if name in config}, []
    if isinstance(moves.get('gateway'), list):
        entries = moves['gateway']
        named = [e['connection_id'] for e in entries if isinstance(e, dict) and e.get('connection_id')]
        moves['gateway'] = [{k: v for k, v in e.items() if k != 'connection_id'} if isinstance(e, dict) else e for e in entries]
    return moves, named


def _connection(Connection):
    rows = list(Connection.objects.filter(config__provider='spreedly').order_by('pk'))
    if len(rows) > 1:
        rows = [c for c in rows if c.status == 'active' and c.is_active]
        if len(rows) != 1:
            _stop('There are several Spreedly Connections and not exactly one is active, so there is no telling which '
                  f'takes over the Setting {PURPOSE}. Leave one of them, or make one active.')
    if rows:
        return rows[0]
    if Connection.objects.filter(ida=IDA).exists():
        _stop(f"The Connection {IDA} is there and its config.provider is not spreedly. Set it to spreedly.")
    now = int(time.time() * 1000)
    return Connection.objects.create(
        uuid=uuid.uuid4(), ida=IDA, name='Spreedly', type='api', purpose='sync', status='draft', is_active=True,
        dt_created=now, dt_modified=now, comments={'public': [{'text': COMMENT}]},
        config={'provider': 'spreedly', 'developer_portal': 'https://docs.spreedly.com', 'settings': {'test_mode': True}},
        rules={'pci': {'no_card_storage': True, 'tokenize_only': True}},
        metadata={'established': '2026-12-27', 'class': 'cash'})


def _off_the_list(Setting):
    for definition in Setting.objects.filter(purpose='wc:model', parent_model='setting'):
        config = definition.config
        lists = config.get('selectlists') if isinstance(config, dict) else None
        offered = lists.get('purpose') if isinstance(lists, dict) else None
        if isinstance(offered, list):
            kept = [o for o in offered if (o.get('value') if isinstance(o, dict) else o) != PURPOSE]
            if kept != offered:
                Setting.objects.filter(pk=definition.pk).update(
                    config={**config, 'selectlists': {**lists, 'purpose': kept}})


def forward(apps, schema_editor):
    Setting, Connection = apps.get_model('core', 'Setting'), apps.get_model('sync', 'Connection')
    settings = list(Setting.objects.filter(purpose=PURPOSE).order_by('pk'))
    if settings:
        held = [_held(setting) for setting in settings]
        moves = held[0][0]
        if any(other != moves for other, _ in held):
            _stop(f'There are {len(settings)} Settings {PURPOSE} and they differ: '
                  f'{", ".join(str(s.pk) for s in settings)}. Delete all but the one that is right.')
        conn = _connection(Connection)
        config = conn.config
        other = sorted(name for name in moves if name in config and config[name] != moves[name])
        if other:
            _stop(f'Connection {conn.pk} ({conn.name}) already holds another {", ".join(other)} than Setting '
                  f'{settings[0].pk}. Take out the wrong one.')
        Connection.objects.filter(pk=conn.pk).update(config={**config, **moves})
        Setting.objects.filter(pk__in=[s.pk for s in settings]).delete()
        print(f'  sync.0018 Setting {PURPOSE} is gone; Connection {conn.pk} ({conn.name}, {conn.status}) holds its '
              f'{", ".join(moves) or "nothing"}')
        named = sorted({pk for _, pks in held for pk in pks}, key=str)
        if named:
            print(f'  sync.0018 its entries named Connection {", ".join(map(str, named))}. Cards are charged through the active '
                  f'Connection whose config.provider is spreedly, and through no other.')
    _off_the_list(Setting)


class Migration(migrations.Migration):

    dependencies = [('sync', '0017_encrypt_connection_keys'),
                    ('transactions', '0083_the_token_rule_says_what_is_kept'),
                    ('core', '0121_rep_works_a_checklist_on_their_documents')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
