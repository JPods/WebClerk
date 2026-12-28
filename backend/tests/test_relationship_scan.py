"""Alice's nightly relationship scan: revenue is what the invoices say (L7b-104), and only the scan's own
keys of metadata.health are written, from the row as it stands (L7b-003)."""
import time

import pytest

from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services.relationship_intelligence import RelationshipIntelligence
from apps.core.models import Contact
from apps.transactions.models import Invoice, Order

pytestmark = pytest.mark.django_db
DAY_MS = 86_400_000


def _customer(name, *invoice_totals, order_days_ago=()):
    contact = Contact.objects.create(email=f'{name.lower()}@example.test', name_first=name, name_last='Buyer')
    now = int(time.time() * 1000)
    Contact.objects.filter(pk=contact.pk).update(dt_created=now - 400 * DAY_MS)
    for days in order_days_ago:
        order = Order.objects.create(contact=contact)
        Order.objects.filter(pk=order.pk).update(dt_created=now - days * DAY_MS, dt_modified=now - days * DAY_MS)
    for total in invoice_totals:
        invoice = Invoice.objects.create(contact=contact)
        Invoice.objects.filter(pk=invoice.pk).update(totals={'total': total})
    contact.refresh_from_db()
    return contact


def test_revenue_and_the_order_interval_are_read():
    contact = _customer('Ann', 100, '250.50', order_days_ago=(100, 130, 160))
    profile = RelationshipIntelligence()._build_customer_profile(contact)
    assert profile['total_revenue'] == 350.5
    assert profile['avg_order_interval_days'] == pytest.approx(30, abs=0.1)
    assert profile['last_order_days_ago'] == 100


def test_only_the_top_fifth_is_called_high_value_and_the_run_reaches_the_end():
    for n in range(4):
        _customer(f'Small{n}', 10, order_days_ago=(120,))
    big = _customer('Big', 9000, order_days_ago=(120,))
    result = RelationshipIntelligence().scan_all()
    assert result['customers']['scanned'] >= 5
    flagged = AliceObservation.objects.filter(dedup_key__startswith='ri:high_value_inactive:')
    assert [o.record_id for o in flagged] == [big.pk] and 'Big Buyer' in flagged[0].message


def test_a_save_made_since_the_scan_read_the_contact_is_kept():
    contact = _customer('Cy', 40, order_days_ago=(20,))
    scan = RelationshipIntelligence()
    profile = scan._build_customer_profile(contact)
    Contact.objects.filter(pk=contact.pk).update(
        metadata={**contact.metadata, 'tags_since': ['new'], 'health': {'completeness': 40, 'total_revenue': 0, 'order_count': 1}})
    version = Contact.objects.get(pk=contact.pk).version
    scan._update_relationship_health(contact, profile, 'stable')
    stored = Contact.objects.get(pk=contact.pk)
    assert stored.metadata['tags_since'] == ['new'] and stored.metadata['health']['completeness'] == 40
    assert stored.metadata['health']['lifecycle'] == 'stable' and stored.metadata['health']['rating'] > 0
    assert 'total_revenue' not in stored.metadata['health'] and 'order_count' not in stored.metadata['health']
    assert stored.version == version
