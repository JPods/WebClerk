"""Payment events (the card webhook) are off in this release, and the Spreedly Connection says so (Bill, 2026-12-28,
Q792: "off and say so. Turning it on is a support issue"). Each Spreedly Connection gets config.webhook_on = false where
it has no such leaf, and the words in its public comments once. A company that already set the leaf keeps it.
The leaf joins the stored list of a Connection's leaves: a save ignores one that is in no list, an admin's too.
A second run finds nothing to do."""
import importlib

from django.db import migrations

SAID = ('Payment events (the webhook) are OFF in this release: WebClerk refuses what Spreedly sends, and a card payment is '
        'confirmed only by the answer to the charge itself. A payment whose answer never came stays at processing: look it '
        'up at Spreedly by its order id, wc3- and the number of the Cash. Turning events on (config.webhook_on) is done '
        'with WebClerk support.')


def _listed(Setting):
    grown = importlib.import_module('apps.core.migrations.0107_cost_log_access_leaves').grown
    for definition in Setting.objects.filter(purpose='wc:model', parent_model__iexact='connection'):
        config = grown(definition.config, 'config.webhook_on') if isinstance(definition.config, dict) else definition.config
        if config != definition.config:
            Setting.objects.filter(pk=definition.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


def forward(apps, schema_editor):
    _listed(apps.get_model('core', 'Setting'))
    Connection = apps.get_model('sync', 'Connection')
    switched = said = 0
    for conn in Connection.objects.filter(config__provider='spreedly').order_by('pk'):
        change = {}
        if 'webhook_on' not in conn.config:
            change['config'] = {**conn.config, 'webhook_on': False}
            switched += 1
        comments = conn.comments if isinstance(conn.comments, dict) else {}
        public = comments.get('public') if isinstance(comments.get('public'), list) else []
        if not any('(the webhook) are OFF' in str(c.get('text') if isinstance(c, dict) else c) for c in public):
            change['comments'] = {**comments, 'public': [*public, {'text': SAID}]}
            said += 1
        if change:
            Connection.objects.filter(pk=conn.pk).update(**change)
    print(f'\n  sync.0019 Spreedly Connections: {switched} given webhook_on = false, {said} told so in their comments')


class Migration(migrations.Migration):

    dependencies = [('sync', '0018_the_gateway_list_is_on_the_connection'), ('core', '0107_cost_log_access_leaves')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
