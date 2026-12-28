"""
Erosion Service Tests
=====================

Tests for the erosion detection pipeline:
  Invoice/Order save → margin erosion detected → Erosion records created
  Cash save → late-payment carrying cost → Erosion record created
  Discount detection → standalone erosion record

Covers:
  1. Margin erosion (invoice vs order, invoice vs quote)
  2. Late-payment carrying cost
  3. Discount erosion
  4. Org erosion summary
  5. No-erosion cases (margin improved, on-time cash)

Run:
    cd webClerk3
    python -m pytest apps/accounts/tests/test_erosion.py -v --no-header -o "addopts="
"""
import pytest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

pytestmark = pytest.mark.django_db(transaction=True)


# ─── Fixtures ────────────────────────────────────────────────────────

@pytest.fixture
def org():
    """Create a test customer org."""
    from apps.orgs.models import OrgBase
    return OrgBase.objects.create(
        company="Erosion Test Customer",
        org_type="customer",
    )


def _document(name, org, cost, qty=10, parent=None, extra=0, **price):
    """A document of ``qty`` units at $100 that cost ``cost`` each, made from ``parent`` line for line;
    ``extra`` more lines of the same."""
    from django.apps import apps
    behind = list(parent.lines.order_by('pk')) if parent else []
    document = apps.get_model('transactions', name).objects.create(
        status='planned', customer=org, parent_id=parent and parent.pk,
        parent_model=parent._meta.model_name if parent else '')
    for i in range(1 + extra):
        document.lines.create(
            quantity={'active': qty}, price={'unit': 100, 'precision': 2, **price}, cost={'unit': cost},
            parent_line_id=behind[i].pk if i < len(behind) else None)
    document.refresh_from_db()
    return document


@pytest.fixture
def quote(org):
    """A quote with 40% margin."""
    return _document('Quote', org, 60)


@pytest.fixture
def order_from_quote(org, quote):
    """An order made from the quote with 35% margin (eroded by 5pp)."""
    return _document('Order', org, 65, parent=quote)


@pytest.fixture
def invoice_from_order(org, order_from_quote):
    """An invoice made from the order with 31% margin (eroded further)."""
    return _document('Invoice', org, 69, parent=order_from_quote)


@pytest.fixture
def invoice_with_discount(org):
    """Create an invoice with a $50 discount applied."""
    from apps.transactions.models import Invoice
    return Invoice.objects.create(
        status='planned',
        customer=org,
        totals={
            'amount': 1000, 'discount': 50, 'total': 950,
            'cost': 600, 'margin': 350, 'margin_pc': 36.84,
        },
    )


@pytest.fixture
def term_net30():
    """Create a Net 30 term for ledger tests."""
    from apps.accounts.models import Term
    return Term.objects.create(
        name="N30",
        description="Net 30 Days",
        period_count=1,
        days_due=30,
    )


@pytest.fixture
def contact():
    """Create a test contact for cash tests."""
    from apps.core.models import Contact
    return Contact.objects.create(
        name_first="Test",
        name_last="Payer",
        email="test.payer@example.com",
    )


# ─── 1. Margin Erosion ───────────────────────────────────────────────

class TestMarginErosion:
    """Tests for detect_margin_erosion()."""

    def test_detects_erosion_invoice_vs_order(self, invoice_from_order, order_from_quote):
        from apps.accounts.services.value_erosion import detect_margin_erosion
        from apps.accounts.models import Erosion

        events = detect_margin_erosion(invoice_from_order)

        # Should detect erosion vs order (margin dropped 350 → 310 = $40)
        assert len(events) >= 1
        order_erosion = [e for e in events if e.parent_model == 'order']
        assert len(order_erosion) == 1
        assert order_erosion[0].amount == Decimal('40')
        assert order_erosion[0].category == 'margin'
        assert order_erosion[0].source_model == 'invoice'
        assert order_erosion[0].org_id == invoice_from_order.customer_id

    def test_walks_full_chain_invoice_to_quote(self, invoice_from_order, order_from_quote, quote):
        from apps.accounts.services.value_erosion import detect_margin_erosion

        events = detect_margin_erosion(invoice_from_order)

        # Should detect erosion vs both order AND quote
        models_found = {e.parent_model for e in events}
        assert 'order' in models_found
        assert 'quote' in models_found

        # Quote erosion: 400 - 310 = $90
        quote_erosion = [e for e in events if e.parent_model == 'quote']
        assert quote_erosion[0].amount == Decimal('90')

    def test_no_erosion_when_margin_improves(self, org):
        """If invoice margin is higher than order, no erosion should be recorded."""
        from apps.accounts.services.value_erosion import detect_margin_erosion

        invoice = _document('Invoice', org, 60, parent=_document('Order', org, 70))
        assert detect_margin_erosion(invoice) == []

    def test_a_partial_invoice_loses_nothing(self, org):
        """Four of ten units, and one line of two, at the margin ordered: nothing was lost (L2c-047)."""
        from apps.accounts.services.value_erosion import detect_margin_erosion

        order = _document('Order', org, 70, parent=_document('Quote', org, 70, extra=1), extra=1)
        assert detect_margin_erosion(_document('Invoice', org, 70, qty=4, parent=order)) == []

    def test_a_partial_invoice_loses_what_its_own_units_lost(self, org):
        """Four units ordered to make 30 each and invoiced to make 20 each lost 40, not the order's rest."""
        from apps.accounts.services.value_erosion import detect_margin_erosion

        events = detect_margin_erosion(_document('Invoice', org, 80, qty=4, parent=_document('Order', org, 70)))
        assert [(e.amount, e.amount_pct, e.category) for e in events] == [(Decimal('40'), Decimal('0.1'), 'margin')]

    def test_a_discount_on_the_invoice_is_named(self, org):
        from apps.accounts.services.value_erosion import detect_margin_erosion

        events = detect_margin_erosion(_document('Invoice', org, 70, parent=_document('Order', org, 70),
                                                 discount_percent=5))
        assert [(e.amount, e.category) for e in events] == [(Decimal('50'), 'discount')]

    def test_a_loss_that_is_gone_is_taken_back(self, org, invoice_from_order):
        from apps.accounts.services.value_erosion import detect_margin_erosion
        from apps.accounts.models import Erosion

        assert detect_margin_erosion(invoice_from_order)
        line = invoice_from_order.lines.get()
        line.cost = {**line.cost, 'unit': 50}
        line.save()
        invoice_from_order.refresh_from_db()
        assert detect_margin_erosion(invoice_from_order) == []
        assert not Erosion.objects.filter(source_model='invoice', source_id=invoice_from_order.pk).exists()

    def test_idempotent_replace(self, invoice_from_order, order_from_quote):
        """Running detect_margin_erosion twice replaces, not duplicates."""
        from apps.accounts.services.value_erosion import detect_margin_erosion
        from apps.accounts.models import Erosion

        detect_margin_erosion(invoice_from_order)
        detect_margin_erosion(invoice_from_order)

        # Should have exactly 2 records (one per ancestor), not 4
        count = Erosion.objects.filter(
            source_model='invoice', source_id=invoice_from_order.id, is_auto=True,
        ).count()
        assert count == 2  # one vs order, one vs quote

    def test_no_parent_returns_empty(self, org):
        """Invoice without parent chain → no erosion."""
        from apps.transactions.models import Invoice
        from apps.accounts.services.value_erosion import detect_margin_erosion

        invoice = Invoice.objects.create(
            status='planned', customer=org,
            totals={'total': 1000, 'cost': 600, 'margin': 400, 'margin_pc': 40},
        )
        events = detect_margin_erosion(invoice)
        assert events == []


# ─── 2. Late Payment Erosion ─────────────────────────────────────────

class TestLatePaymentErosion:
    """Tests for detect_late_payment()."""

    def test_detects_late_payment(self, org, term_net30, contact):
        from apps.transactions.models import Invoice, Cash
        from apps.accounts.services.terms_ledger import apply_terms_for_invoice
        from apps.accounts.services.value_erosion import detect_late_payment

        invoice = Invoice.objects.create(
            status='planned', customer=org,
            totals={'total': 1000, 'amount': 1000},
            prefs={'terms': {'id': str(term_net30.id)}},
        )
        apply_terms_for_invoice(invoice, term=term_net30, replace=True)

        # Backdate ledger due date to 15 days ago
        from apps.accounts.models import Ledger
        ledger = Ledger.objects.filter(invoice_id=invoice.id).first()
        ledger.dt_due = datetime.now(timezone.utc) - timedelta(days=15)
        ledger.save(update_fields=['dt_due'])

        cash = Cash.objects.create(
            invoice=invoice, amount=Decimal('500'),
            dt_cash=datetime.now(timezone.utc),
            status='complete',
            contact_id=contact.id,
        )

        erosion = detect_late_payment(cash)

        assert erosion is not None
        assert erosion.category == 'late-payment'
        assert erosion.amount > 0
        assert erosion.org_id == org.id
        # 500 * 0.0005 * 15 = $3.75
        assert erosion.amount == Decimal('3.75')

    def test_no_erosion_on_time_cash(self, org, term_net30, contact):
        """Cash before due date → no erosion."""
        from apps.transactions.models import Invoice, Cash
        from apps.accounts.services.terms_ledger import apply_terms_for_invoice
        from apps.accounts.services.value_erosion import detect_late_payment

        invoice = Invoice.objects.create(
            status='planned', customer=org,
            totals={'total': 1000, 'amount': 1000},
            prefs={'terms': {'id': str(term_net30.id)}},
        )
        apply_terms_for_invoice(invoice, term=term_net30, replace=True)

        # Due date is 30 days from now — cash today is on time
        cash = Cash.objects.create(
            invoice=invoice, amount=Decimal('500'),
            dt_cash=datetime.now(timezone.utc),
            status='complete',
            contact_id=contact.id,
        )

        erosion = detect_late_payment(cash)
        assert erosion is None


# ─── 3. Discount Erosion ─────────────────────────────────────────────

class TestDiscountErosion:
    """Tests for detect_discount_erosion()."""

    def test_detects_discount(self, invoice_with_discount):
        from apps.accounts.services.value_erosion import detect_discount_erosion

        erosion = detect_discount_erosion(invoice_with_discount)

        assert erosion is not None
        assert erosion.category == 'discount'
        assert erosion.amount == Decimal('50')
        assert erosion.source_model == 'invoice'

    def test_no_discount_no_erosion(self, org):
        """Invoice with no discount → no erosion."""
        from apps.transactions.models import Invoice
        from apps.accounts.services.value_erosion import detect_discount_erosion

        invoice = Invoice.objects.create(
            status='planned', customer=org,
            totals={'total': 1000, 'cost': 600, 'margin': 400, 'discount': 0},
        )
        erosion = detect_discount_erosion(invoice)
        assert erosion is None


# ─── 4. Org Summary ──────────────────────────────────────────────────

class TestOrgErosionSummary:
    """Tests for get_org_erosion_summary()."""

    def test_summary_aggregates(self, invoice_from_order, order_from_quote, quote, invoice_with_discount):
        from apps.accounts.services.value_erosion import (
            detect_margin_erosion, detect_discount_erosion, get_org_erosion_summary,
        )

        # Generate erosion events
        detect_margin_erosion(invoice_from_order)
        detect_discount_erosion(invoice_with_discount)

        org_id = invoice_from_order.customer_id
        summary = get_org_erosion_summary(org_id, days=90)

        assert summary['total'] > 0
        assert summary['count'] >= 2
        assert 'margin' in summary['by_category']
        assert summary['period_days'] == 90


# ─── 5. Metadata ↔ Erosion Sync ──────────────────────────────────────

class TestMetadataErosionSync:
    """Tests for sync_metadata_erosions() and post_save_hook integration."""

    def test_sync_creates_erosion_and_writes_back_id(self, org):
        """Pending metadata entry → Erosion record created → erosion_id written back."""
        from apps.accounts.services.value_erosion import sync_metadata_erosions
        from apps.accounts.models import Erosion

        org.metadata.setdefault('small_stings', [])
        org.metadata['small_stings'].append({
            'category': 'price-override',
            'amount': 12.50,
            'dt': 1709913600000,
            'note': 'Manual override on widget',
            'erosion_id': None,
        })
        org.save()

        count = sync_metadata_erosions(org)

        assert count == 1
        entry = org.metadata['small_stings'][0]
        assert entry['erosion_id'] is not None
        erosion = Erosion.objects.get(pk=entry['erosion_id'])
        assert erosion.category == 'price-override'
        assert erosion.amount == Decimal('12.50')
        assert erosion.source_model == 'orgbase'
        assert erosion.source_id == org.id
        assert erosion.is_auto is False

    def test_sync_skips_already_synced_entries(self, org):
        """Entries with existing erosion_id should not be re-created."""
        from apps.accounts.services.value_erosion import sync_metadata_erosions

        org.metadata.setdefault('erosions', [])
        org.metadata['erosions'].append({
            'category': 'margin',
            'amount': 100.00,
            'dt': 1709913600000,
            'note': 'Already synced',
            'erosion_id': 999,  # already synced
        })
        org.save()

        count = sync_metadata_erosions(org)
        assert count == 0

    def test_sync_handles_both_arrays(self, org):
        """Both small_stings and erosions arrays are processed."""
        from apps.accounts.services.value_erosion import sync_metadata_erosions
        from apps.accounts.models import Erosion

        org.metadata.setdefault('small_stings', [])
        org.metadata.setdefault('erosions', [])
        org.metadata['small_stings'].append({
            'category': 'discount',
            'amount': 5.00,
            'dt': 1709913600000,
            'note': 'Sting 1',
        })
        org.metadata['erosions'].append({
            'category': 'rework',
            'amount': 250.00,
            'dt': 1709913600000,
            'note': 'Rework cost',
        })
        org.save()

        count = sync_metadata_erosions(org)

        assert count == 2
        assert org.metadata['small_stings'][0]['erosion_id'] is not None
        assert org.metadata['erosions'][0]['erosion_id'] is not None
        assert Erosion.objects.count() == 2

    def test_sync_ignores_zero_amount(self, org):
        """Entries with zero or negative amount are skipped."""
        from apps.accounts.services.value_erosion import sync_metadata_erosions

        org.metadata.setdefault('small_stings', [])
        org.metadata['small_stings'].append({
            'category': 'other',
            'amount': 0,
            'note': 'Zero amount',
        })
        org.save()

        count = sync_metadata_erosions(org)
        assert count == 0

    def test_the_save_base_syncs_erosions(self, org):
        """The save door's base tail syncs pending erosion annotations, for every model."""
        from apps.accounts.models import Erosion

        org.metadata.setdefault('erosions', [])
        org.metadata['erosions'].append({
            'category': 'bad-debt',
            'amount': 500.00,
            'dt': 1709913600000,
            'note': 'Write-off',
        })
        org.save()

        from apps.core.services.save import _sync_erosions
        assert _sync_erosions(org) == ['1 erosion record(s) created']

        # Verify the Erosion record exists
        assert Erosion.objects.filter(
            source_model='orgbase',
            source_id=org.id,
            category='bad-debt',
        ).exists()

        # Verify erosion_id was written back
        org.refresh_from_db()
        entry = org.metadata['erosions'][0]
        assert entry['erosion_id'] is not None
