"""A Pending a service writes is made at the level the save door gives a new record.

The walk of a fresh install (test_install_end_to_end.py) found them at the column's default, 0,
which only an admin reads: a stock movement was hidden from the employees whose role reads
Pendings. What a role may not read elsewhere stays at 0: a log entry waiting to be written, and
a payload waiting to go out over a Connection."""
import pytest

from apps.core.models import Contact, Pending
from apps.core.models.pending import BUNDLE_OUT_PURPOSE, DEFICIT_PURPOSE, LOG_WRITE_PURPOSE
from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.record_serialize import visible_queryset
from apps.products.models import Item
from apps.products.services.inventory.inventory_allocate import allocate

pytestmark = pytest.mark.django_db


@pytest.fixture
def employee():
    """A role whose access reads every Pending, and whose level is not an admin's."""
    return Actor(user=Contact.objects.create(email='level@pending.fake', role='agent', is_active=True))


def _sees(actor, pending):
    return visible_queryset('pending', actor=actor)[1].filter(pk=pending.pk).exists()


def test_the_pending_a_service_writes_is_seen_by_an_employee(employee):
    item = Item.objects.create(name='Span', ida='SPAN-L', quantity={'on_hand': 10, 'available': 10})
    allocate(item.pk, 2, acted_by='test')
    made = Pending.objects.get(model_name='item', record_id=str(item.pk))
    assert made.security_level == access.new_record_level('pending')
    assert _sees(employee, made)


def test_a_higher_level_is_kept_and_a_later_save_changes_none(employee):
    high = Pending.objects.create(purpose=DEFICIT_PURPOSE, model_name='item', security_level=6)
    assert high.security_level == 6 and not _sees(employee, high)
    made = Pending.objects.create(purpose=DEFICIT_PURPOSE, model_name='item')
    Pending.objects.filter(pk=made.pk).update(security_level=0)
    made.refresh_from_db()
    made.save()
    made.refresh_from_db()
    assert made.security_level == 0                 # what an admin hid stays hidden


@pytest.mark.parametrize('purpose', [LOG_WRITE_PURPOSE, BUNDLE_OUT_PURPOSE])
def test_a_log_entry_or_an_outgoing_payload_stays_with_the_admin(employee, purpose):
    held = Pending(purpose=purpose, model_name='log', dt_processed=1)
    held.save()
    assert held.security_level == 0 and not _sees(employee, held)
