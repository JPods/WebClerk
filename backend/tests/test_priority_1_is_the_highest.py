"""Priority 1 is the highest and 6 the lowest: the Action's and the Project's own select list. The Actions the server
opens by itself were numbered the other way (1 low to 4 critical), so a stock change that did not apply was written
"4 - Normal" and a price under its floor "1 - Highest" (live walk 2027-01-01, fault 2).
A failing hook's Action: test_verbs; a cost set by an agent: test_agent_cost_log.
"""
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings

from apps.core.models import Action
from apps.core.services.door import Actor

pytestmark = pytest.mark.django_db


def _opened(title):
    return Action.objects.get(action__en__startswith=title).priority


def test_stock_saved_and_not_applied_is_the_highest():
    from apps.products import tasks
    tasks._tell_stuck_stock(1, [{'pending_id': 1, 'item_id': None, 'name': 'line added', 'dt_created': 0}])
    assert Action.objects.get(refs__stuck_stock__key=tasks.STUCK_KEY).priority == 1


def test_stock_below_zero_is_high():
    from apps.products.services.inventory.inventory_layers import _create_deficit_alert
    _create_deficit_alert(SimpleNamespace(ida='NEG-1', name='Neg'), Decimal('2'), 'b', 'sold')
    assert _opened('Negative inventory: NEG-1') == 2


def test_a_price_under_its_floor_is_low():
    from apps.products.models import Item
    from apps.products.services.price_resolver import flag_below_margin
    item = Item.objects.create(ida='LOW-1', sku='LOW-1', name='Low')
    flag_below_margin(item, SimpleNamespace(price=1, resolved_by='retail', unit_cost=1, cost_basis='average', margin_pct=0,
                                            margin_floor=10, below_margin_floor=True, catalog_id=None,
                                            catalog_name=''), 1)
    assert _opened('Below-margin price: LOW-1') == 5


@pytest.mark.usefixtures('chart_of_accounts')
@pytest.mark.parametrize('severity, priority', [(5, 1), (3, 3), (1, 5)])
def test_the_worst_small_sting_is_the_highest(severity, priority):
    from apps.accounts.services.small_sting import file_small_sting
    from apps.accounts.models import Term
    from apps.core.models import Contact
    Term.objects.get_or_create(ida='N10', defaults={'name': 'N10', 'days_due': 10, 'is_active': True})   # a sting's own term
    from apps.orgs.models import OrgBase
    org = OrgBase.objects.create(company='Stung Customer Co', org_type='customer', is_active=True)
    filer = Contact.objects.create(email='sting-filer@example.com', role='admin', is_active=True, customer=org)
    out = file_small_sting(Actor(user=filer, kind='user', source='command'), complaint='Pod stalled', severity=severity)
    assert Action.objects.get(pk=out['action_id']).priority == priority


def test_the_help_says_which_end_is_the_highest():
    from apps.core.management.commands import seed_coaching
    shipped = (Path(settings.BASE_DIR) / 'settings-bundle.json').read_text()
    source = Path(seed_coaching.__file__).read_text()
    told = [s['config']['help']['fields']['priority'] for s in json.loads(shipped)['settings']
            if s.get('parent_model') in ('action', 'project') and s.get('purpose') == 'wc:model']
    assert len(told) == 2 and all(t.startswith('1 is the highest') for t in told)
    assert '1 = low, 5 = urgent' not in source and 'ordering=-priority' not in source and "ordering: '-priority'" not in source


@pytest.mark.parametrize('path', ['settings-bundle.json', 'backend/settings-bundle.json', 'backend/init-bundle.json', 'backend/demo-bundle.json'])
def test_a_projects_list_offers_what_its_rule_takes_and_an_actions_keeps_6(path):
    """A project takes 1 to 5; its list offered "6 - Lowest", which every save refused (Q920: "drop 6")."""
    from apps.transactions.models import project
    shipped = json.loads((Path(settings.BASE_DIR).parent / path).read_text())['settings']
    lists = {s['parent_model']: held['priority'] for s in shipped if s.get('purpose') == 'wc:model'
             for key in ('selectlists', 'select_lists') if 'priority' in (held := (s.get('config') or {}).get(key) or {})
             and s['parent_model'] in ('action', 'project')}
    assert [o['value'] for o in lists['project']] == list(range(project.PRIORITY_MIN, project.PRIORITY_MAX + 1))
    assert lists['project'][-1] == {'label': '5 - Low', 'value': 5}
    assert [o['value'] for o in lists['action']] == [1, 2, 3, 4, 5, 6]
