"""A stock change that did not apply reaches a person (L4a-004, L4a-019, L4a-005)."""
import pytest

from apps.core.models import Action, Contact, Pending
from apps.products import dispatch_pending, tasks
from apps.products.models import Item
from apps.products.services.inventory.inventory_metrics import summarize_inventory_metrics

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    return Contact.objects.create(email='stock-admin@example.com', role='admin', is_active=True, is_staff=True)


def _stuck(ida, minutes=10, purpose='inventory-line-add'):
    """A stock change saved and not applied, as a locked item leaves it."""
    item = Item.objects.create(ida=ida, sku=ida, name=ida, quantity={'on_hand': 5, 'available': 5})
    pending = Pending.objects.create(model_name='item', record_id=str(item.pk), purpose=purpose,
                                     name='orderline 1: line added', changes={'on_so': 1})
    Pending.objects.filter(pk=pending.pk).update(dt_processed=0, dt_created=pending.dt_created - minutes * 60000)
    return pending


def _told():
    return Action.objects.filter(refs__stuck_stock__key=tasks.STUCK_KEY)


def test_a_stuck_stock_change_is_told_to_the_admins_once(admin):
    pending = _stuck('STUCK-1')
    assert tasks.check_stale_inventory_records()['stale_count'] == 1
    assert tasks.check_stale_inventory_records()['stale_count'] == 1
    action = _told().get()
    assert {'id': admin.pk} in [{'id': a['id']} for a in action.assigned_to]
    assert 'STUCK-1' in action.description['en'] and f'Pending {pending.pk}' in action.description['en']


def test_the_action_follows_what_is_stuck_and_closes(admin):
    first = _stuck('STUCK-1')
    tasks.check_stale_inventory_records()
    second = _stuck('STUCK-2')
    tasks.check_stale_inventory_records()
    assert 'STUCK-2' in _told().get().description['en']
    Pending.objects.filter(pk__in=[first.pk, second.pk]).update(dt_processed=1)
    assert tasks.check_stale_inventory_records()['stale_count'] == 0
    assert _told().get().status == 'complete'


def test_a_shortage_and_a_fresh_change_raise_nothing(admin):
    _stuck('SHORT', purpose='inventory-deficit')
    _stuck('FRESH', minutes=0)
    assert tasks.check_stale_inventory_records()['stale_count'] == 0
    assert not _told().exists()


def test_the_summary_counts_an_open_stock_change():
    _stuck('STUCK-1')
    found = summarize_inventory_metrics(include_samples=True)
    assert found['pending_adjustments']['counts']['unprocessed'] == 1
    assert len(found['samples']['pending_adjustments']) == 1
