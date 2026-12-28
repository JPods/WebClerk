"""Two faults of a fresh installation (w14, 2026-12-26): no login could read a currency or a tag, and the
dashboard asked for fields no record has, because the packages held the card of September."""
import json

import pytest
from django.core.management import call_command
from django.test import Client

from tests.shipped_reports import BACKEND, dd_cards
from tests.utils import sign_in

FILES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')


@pytest.mark.parametrize('name', FILES)
def test_every_shipped_file_holds_the_same_cards_and_every_figure_is_a_field(name):
    """L8b-083: the packages asked for order.total, which no order has. They are the one source of the cards."""
    from apps.core.constants.model_registry import get_model_meta
    from apps.core.services.dashboard.dd_card_metrics import _expression
    shipped = dd_cards(name)
    assert shipped == dd_cards()
    asked = 0
    for model_key, card in shipped['cards'].items():
        for metric in card.get('metrics') or ():
            for path in metric.get('fields') or [metric['field']]:
                _expression(get_model_meta(model_key).import_model(), model_key, path)      # refuses a name the model lacks
                asked += 1
    assert asked > 40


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
