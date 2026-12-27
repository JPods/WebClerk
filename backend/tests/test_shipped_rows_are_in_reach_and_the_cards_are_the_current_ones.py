"""Two faults of a fresh installation (w14, 2026-12-26): no login could read a currency or a tag, and the
dashboard asked for fields no record has, because the packages held the card of September."""
import json

import pytest
from django.core.management import call_command
from django.test import Client

from apps.core.management.commands.seed_dd_cards import DD_CARD_CONFIG
from tests.shipped_reports import BACKEND
from tests.utils import sign_in

FILES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')


@pytest.mark.parametrize('name', FILES)
def test_every_shipped_file_holds_the_card_the_seed_writes(name):
    settings = json.loads((BACKEND / name).read_text())['settings']
    assert [s['config'] for s in settings if s['ida'] == 'wc-dd-card-base'] == [DD_CARD_CONFIG]


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_an_employee_reads_the_currencies_and_tags_through_the_route():
    from apps.accounts.models import Currency
    from apps.core.models import Contact, Setting
    from apps.docs.models import Tag
    Setting.objects.filter(purpose='wc:model').delete()          # conftest's; the installation brings its own
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')
    call_command('load_demo_data', input=str(BACKEND / 'demo-bundle.json'))
    client = sign_in(Client(), Contact.objects.create(email='sales@install.fake', role='sales', is_active=True))
    for model, stored in (('currency', Currency), ('tag', Tag)):
        answer = client.get(f'/wcapi/{model}/?limit=100')
        assert answer.status_code == 200, answer.content
        assert stored.objects.exists() and answer.json()['data']['total'] == stored.objects.count(), model
