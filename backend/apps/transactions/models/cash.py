from decimal import Decimal

from django.db import models, transaction
from django.utils.timezone import now as django_now

from common.models import BaseModel
from apps.transactions.models.hard_delete import HardDeleteOnly
from apps.transactions.choices import CASH_GATEWAY_CHOICES, CASH_STATUS_CHOICES


def default_refs() -> dict:
    """Default refs structure for cash lineage tracking."""
    return {
        "invoice_ids": [],   # AR: invoice IDs this cash applies to
        "receipt_ids": [],   # AP: receipt IDs this cash applies to
        "order_ids": [],     # Related order IDs for tracking
        "source": {"type": "", "id": 0}  # Source transaction reference
    }


def default_metadata() -> dict:
    """Default metadata structure for reconciliation and additional data."""
    return {
        "reconciliation": {
            "batch_id": None,
            "statement_date": None,
            "notes": ""
        },
        "gateway_metadata": {},
        "processing_fees": [],
        "audit_trail": []
    }




def signed_sum(field: str = 'amount'):
    """The aggregate of a cash field as money moved: what came in, less what went out."""
    return models.Sum(models.Case(models.When(type='cash-out', then=-models.F(field)), default=models.F(field)))


class Cash(HardDeleteOnly, BaseModel):
    """Cash — cash in (AR) and cash out (AP).

    Its amounts are positive and its type is the direction (Bill, Q540 and Q548, 2026-12-24). Whoever
    needs the direction in the number reads ``signed_amount``, ``signed_available`` or ``signed_sum``.

    cash-in: customer pays us → applied to Invoice via a Pending application record.
    cash-out: we pay vendor → applied to Receipt via the same pending path.
    """

    CASH_TYPE_CHOICES = [
        ('cash-in', 'Cash In'),        # money in — AR
        ('cash-out', 'Cash Out'),      # money out — AP
    ]

    type = models.CharField(
        max_length=20,
        choices=CASH_TYPE_CHOICES,
        default='', blank=True,
        db_index=True,
        help_text="Which way the money went: cash-in was received, cash-out was paid out. Blank only while there is no amount"
    )

    # Where this cash was created — polymorphic parent
    parent_id = models.BigIntegerField(
        blank=True, null=True, db_index=True,
        help_text="Record number of the document where this cash was entered"
    )
    parent_model = models.CharField(
        max_length=20, blank=True, default='',
        db_index=True,
        help_text="Kind of document where this cash was entered: order, invoice, customer or purchase"
    )

    # Parent transaction references
    invoice = models.ForeignKey(
        'transactions.Invoice',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cash_entries',
        db_column='invoice_id',
        help_text="The invoice this cash was received for. If the invoice is deleted, the cash stays and is free to use again"
    )
    purchase = models.ForeignKey(
        'transactions.Purchase',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cash_entries',
        db_column='purchase_id',
        help_text="The purchase this cash was paid for. If the purchase is deleted, the cash stays"
    )
    receipt = models.ForeignKey(
        'transactions.Receipt',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cash_entries',
        db_column='receipt_id',
        help_text="The receipt this cash pays. If the receipt is deleted, the cash stays and is free to use again"
    )
    contact_id = models.BigIntegerField(
        null=True, blank=True, db_index=True,
        help_text="Record number of the person who paid or was paid"
    )
    customer = models.ForeignKey(
        'orgs.OrgBase',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cash_entries_as_customer',
        db_column='customer_id',
        help_text="The customer who paid, or who was refunded"
    )
    vendor = models.ForeignKey(
        'orgs.OrgBase',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cash_entries_as_vendor',
        db_column='vendor_id',
        help_text="The vendor who was paid, or who refunded us"
    )
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, help_text="How much money moved, always positive. Type says which way it went")
    available = models.DecimalField(max_digits=15, decimal_places=2, default=0, help_text="Amount not yet used: amount less any card surcharge and less what has been applied to invoices or receipts")
    tendered = models.DecimalField(max_digits=15, decimal_places=2, default=0, help_text="Money handed over, which may be more than the amount")
    change = models.DecimalField(max_digits=15, decimal_places=2, default=0, help_text="Money given back: tendered less amount, when more was handed over")
    dt_cash = models.DateTimeField(null=True, blank=True, default=django_now, help_text="When the money moved")
    method = models.CharField(
        max_length=100,
        blank=True,
        help_text="How it was paid, such as cash, a check and its bank, or a card. WebClerk sets it to card when a card is charged"
    )
    terms = models.CharField(max_length=40, blank=True, default='', help_text="Code of the payment terms, such as N30 or COD")
    category = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        help_text="What the money was for, such as standard, deposit, prepayment, refund or write-off. It decides the ledger account"
    )
    reference_number = models.CharField(max_length=100, blank=True, help_text="Check number or other number that identifies the payment")

    # Cash gateway integration fields
    gateway = models.CharField(
        max_length=20,
        choices=CASH_GATEWAY_CHOICES,
        default='manual',
        help_text="Who processed the card: spreedly, or manual when no card processor was used"
    )
    gateway_transaction_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="The card processor's number for this payment. Set by WebClerk"
    )
    gateway_payment_intent_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="The card processor's number for the request to pay. Each can be used once"
    )
    # status — inherited from CoreModel
    gateway_response = models.JSONField(
        null=True,
        blank=True,
        help_text="What the card processor answered: whether the charge went through, and its message"
    )
    dt_processed = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the card was charged"
    )
    # The journal lock, as on every header (Bill, 2026-09-28: dt_journaled is the one mark).
    dt_journaled = models.BigIntegerField(default=0, db_index=True,
        help_text="When the cash was posted to the ledger, UTC milliseconds. 0 means not posted; once posted, its money cannot be changed")
    reconciled = models.BooleanField(
        default=False,
        help_text="Yes when the cash has been matched to the bank statement. It can no longer be canceled or voided"
    )
    dt_reconciliation = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Meant for when the cash was matched to the bank statement. WebClerk does not fill it in"
    )
    fee_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Card surcharge the customer paid, included in the amount. It is the company's income, not the customer's credit"
    )

    # Counterparty snapshot
    company = models.JSONField(default=dict, blank=True,
        help_text="Who paid or was paid: record number, account code, name and contact details, as they were then")

    # JSONB fields for lineage tracking and metadata
    refs = models.JSONField(
        default=default_refs,
        blank=True,
        null=True,
        help_text="Other records this cash belongs with, such as orders and invoices"
    )
    metadata = models.JSONField(
        default=default_metadata,
        blank=True,
        null=True,
        help_text="Details WebClerk keeps about this cash: ledger accounts, surcharge, exchange gain or loss, and what was done to it"
    )

    class Meta:
        # This class carried TWO `class Meta` blocks. The second silently
        # replaced the first, so its `db_table = "cash_entries"` never took effect
        # and the table is the Django default, transactions_cash — which is what
        # the database actually holds. The false declaration is dropped rather
        # than honoured: honouring it would be a table rename nobody asked for.
        constraints = [
            # Webhook dedup: prevent duplicate cash from the same gateway event
            models.UniqueConstraint(
                fields=['gateway_payment_intent_id'],
                condition=~models.Q(gateway_payment_intent_id=''),
                name='uniq_cash_gateway_intent',
            ),
            # Which way it went is its type's to say (Bill, Q540).
            models.CheckConstraint(condition=models.Q(amount__gte=0), name='cash_amount_is_positive'),
        ]

    def __str__(self):
        if self.invoice_id:
            parent = f"Invoice #{self.invoice_id}"
        elif self.receipt_id:
            parent = f"Receipt #{self.receipt_id}"
        elif self.purchase_id:
            parent = f"Purchase #{self.purchase_id}"
        else:
            parent = "unlinked"
        return f"Cash #{self.id} - {self.type} {self.amount:.2f} ({self.status}) for {parent}"

    def mark_as_completed(self):
        """Mark cash as completed"""
        self.status = 'complete'
        self.dt_processed = models.functions.Now()
        self.save()

    def mark_as_failed(self, reason=None):
        """Mark cash as failed"""
        self.status = 'failed'
        self.save()
        if reason:
            from apps.core.services.comment_stamp import append_comment
            append_comment(self, 'process', f"Failure reason: {reason}", source='cash')
            type(self).objects.filter(pk=self.pk).update(comments=self.comments)

    def reconcile(self):
        """Mark cash as reconciled"""
        self.reconciled = True
        self.dt_reconciliation = models.functions.Now()
        self.save()

    def add_invoice_ref(self, invoice_id: int):
        """Add an invoice reference to the refs field"""
        if not self.refs:
            self.refs = default_refs()
        if invoice_id not in self.refs.get('invoice_ids', []):
            self.refs['invoice_ids'].append(invoice_id)
            self.save(update_fields=['refs'])

    def add_receipt_ref(self, receipt_id: int):
        """Add a receipt reference to the refs field"""
        if not self.refs:
            self.refs = default_refs()
        if receipt_id not in self.refs.get('receipt_ids', []):
            if 'receipt_ids' not in self.refs:
                self.refs['receipt_ids'] = []
            self.refs['receipt_ids'].append(receipt_id)
            self.save(update_fields=['refs'])

    def add_order_ref(self, order_id: int):
        """Add an order reference to the refs field"""
        if not self.refs:
            self.refs = default_refs()
        if order_id not in self.refs.get('order_ids', []):
            self.refs['order_ids'].append(order_id)
            self.save(update_fields=['refs'])

    def set_source_ref(self, ref_type: str, ref_id: int):
        """Set the source reference"""
        if not self.refs:
            self.refs = default_refs()
        self.refs['source'] = {'type': ref_type, 'id': ref_id}
        self.save(update_fields=['refs'])

    def add_reconciliation_note(self, note: str):
        """Add a note to reconciliation metadata"""
        if not self.metadata:
            self.metadata = default_metadata()
        reconciliation = self.metadata.get('reconciliation', {})
        reconciliation['notes'] = note
        self.metadata['reconciliation'] = reconciliation
        self.save(update_fields=['metadata'])

    GATEWAY_SAFE_KEYS = frozenset({
        'id', 'status', 'amount', 'currency', 'created', 'captured',
        'refunded', 'transaction_id', 'order_id', 'cash_id',
        'intent_id', 'capture_id', 'refund_id', 'fee', 'net',
        'cash_method_type', 'last4',
        'receipt_url', 'failure_code', 'failure_message', 'outcome',
        'succeeded', 'state', 'message',       # how the charge ended, and why (record_outcome)
    })

    @classmethod
    def sanitize_gateway_response(cls, raw: dict) -> dict:
        """Strip PII and card data from gateway response before storage.

        Keeps only safe keys: transaction IDs, status, amounts, timestamps,
        the card's last4 (nothing else of the card: Bill, Q774), failure info.
        """
        if not raw or not isinstance(raw, dict):
            return raw or {}
        sanitized = {}
        for key, value in raw.items():
            k = key.lower().replace('-', '_')
            if k in cls.GATEWAY_SAFE_KEYS:
                sanitized[key] = value
            elif isinstance(value, dict):
                nested = cls.sanitize_gateway_response(value)
                if nested:
                    sanitized[key] = nested
        return sanitized

    def _populate_company_snapshot(self):
        """Copy company snapshot from the linked customer or vendor OrgBase + contact."""
        org = None
        if self.customer_id:
            try:
                org = self.customer
            except Exception:
                pass
        if not org and self.vendor_id:
            try:
                org = self.vendor
            except Exception:
                pass
        if not org:
            return
        # Resolve contact from the cash's contact_id if present
        contact = None
        if self.contact_id:
            from apps.core.models import Contact as ContactModel
            contact = ContactModel.objects.filter(pk=self.contact_id).first()
        current = self.company if isinstance(self.company, dict) else {}
        # Posted, it keeps the name it was posted with (Bill, Q798); unposted, a rename reaches it (party_rename).
        if self.dt_journaled and current.get('name'):
            return
        # One taken before the org had a contact names none, and is taken again now that it has.
        if (current.get('id') == org.id
                and current.get('name')
                and current.get('contact_id') == (contact.pk if contact else org.contact_id)):
            return
        self.company = org.build_company_snapshot(contact=contact)

    #: The category that marks cash paid to a vendor before the bill: it is the vendor's credit
    #: (accounts payable), not an expense, until a receipt uses it (Bill, 2026-12-20, Q417).
    PREPAYMENT = 'prepayment'

    @property
    def is_prepayment(self) -> bool:
        return self.category == self.PREPAYMENT

    @property
    def is_paid_out(self) -> bool:
        return self.type == 'cash-out'

    @property
    def signed_amount(self) -> Decimal:
        """The amount as money moved: positive in, negative out."""
        amount = Decimal(str(self.amount or 0))
        return -amount if self.is_paid_out else amount

    @property
    def signed_available(self) -> Decimal:
        """What is left to apply, as money moved: positive in, negative out."""
        available = Decimal(str(self.available or 0))
        return -available if self.is_paid_out else available

    #: The connection-payservice purpose (cash_commands.PAYSERVICE): a card payment, empty until its pay.
    PAYSERVICE = 'connection-payservice'

    def implied_type(self) -> str:
        """Which way the money goes when no type was given, from what the record is for; '' when nothing says.
        The one place it is worked out. A card payment and one on an invoice, an order or a customer is
        received; a vendor prepayment and one on a receipt or a purchase is paid out; on an invoice or a
        receipt that is a credit it goes the other way. A vendor alone does not say: we pay them, and they
        send money back."""
        if self.purpose == self.PAYSERVICE:
            return 'cash-in'
        if self.is_prepayment:
            return 'cash-out'
        for name, way, other in (('invoice', 'cash-in', 'cash-out'), ('receipt', 'cash-out', 'cash-in')):
            if getattr(self, f'{name}_id'):
                document = getattr(self, name)
                return other if float((document.totals or {}).get('total') or 0) < 0 else way
        if self.purchase_id or self.parent_model in ('purchase', 'receipt'):
            return 'cash-out'
        if self.parent_model in ('order', 'invoice', 'customer') or (self.customer_id and not self.vendor_id):
            return 'cash-in'
        return ''

    def _take_direction(self, kwargs):
        """A type not given is implied, once there is money to direct, or it is asked for. An empty draft
        stays blank: what it is for may still change."""
        amount = Decimal(str(self.amount or 0))
        if self.type or not (amount > 0 or self.purpose == self.PAYSERVICE):
            return
        self.type = self.implied_type()
        if not self.type:
            from apps.core.services.door import Refused
            raise Refused(400, 'cash_type_required',
                          f'Say which way this {amount} went: set type to cash-in if it was received, or to cash-out '
                          f'if it was paid out.' + (' A payment to a vendor is cash-out; money back from one is '
                                                    'cash-in.' if self.vendor_id else ''),
                          {'field': 'type', 'types': [value for value, _ in self.CASH_TYPE_CHOICES]})
        if kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = list({*kwargs['update_fields'], 'type'})

    def _assert_amount_and_direction(self):
        """An amount is positive and the type is one of the two directions (Bill, Q540); a record with no
        amount may have none yet."""
        from apps.core.services.door import Refused
        directions = [value for value, _ in self.CASH_TYPE_CHOICES]
        if self.type and self.type not in directions:
            raise Refused(400, 'cash_type', f'A cash record is cash-in (money received) or cash-out (money paid '
                          f'out), not {self.type!r}.', {'type': self.type, 'types': directions})
        if Decimal(str(self.amount or 0)) < 0:
            raise Refused(400, 'cash_amount_positive', f'The amount of a cash record is always positive, and '
                          f'{self.amount} was given. For money paid out, set type to cash-out and enter '
                          f'{abs(Decimal(str(self.amount)))}.', {'amount': str(self.amount)})

    def _assert_prepayment_is_paid_to_a_vendor(self):
        if self.is_prepayment and self.amount and not (self.is_paid_out and self.vendor_id):
            from apps.core.services.door import Refused
            raise Refused(400, 'prepayment_needs_vendor',
                          'A prepayment is money paid out to a vendor. '
                          + ('Name the vendor.' if self.is_paid_out else 'Set type to cash-out.')
                          + ' Or choose another category.', {'category': self.category})

    #: Statuses in which a card Cash has not (yet) received money.
    UNSETTLED_GATEWAY_STATUSES = (None, '', 'pending', 'processing', 'charge-unknown')

    @property
    def holds_money(self) -> bool:
        """Money actually moved. An empty Cash (saved for its id), a failed one, one
        that ended (void, canceled: services/ended.py), and a card Cash not yet charged hold none: they credit no one's balance and
        cannot be applied. Manual cash (a check, cash in hand) holds what it says."""
        from apps.transactions.services.ended import is_ended
        if self.purpose == self.PAYSERVICE or self.status == 'failed' or is_ended(self):
            return False
        if self.gateway and self.gateway != 'manual':
            return self.status not in self.UNSETTLED_GATEWAY_STATUSES
        return True

    def _amount_is_changing(self, update_fields) -> bool:
        if update_fields is not None and 'amount' not in update_fields:
            return False
        stored = type(self).objects.filter(pk=self.pk).values_list('amount', flat=True).first()
        return stored is not None and stored != Decimal(str(self.amount or 0))

    def save(self, *args, **kwargs):
        self._assert_amount_and_direction()
        self._take_direction(kwargs)
        self._assert_prepayment_is_paid_to_a_vendor()
        self._populate_company_snapshot()
        filling_new = getattr(self, '_filling_new', False) and self.holds_money
        if not self.pk or filling_new:
            # New cash — inserted, or saved empty by `new` and now filled with money (a
            # payservice Cash keeps 0 until the gateway succeeds: it holds none till then)
            if not self.available and self.holds_money:
                from apps.transactions.services.cash.cash_pending import surcharge_in
                self.available = self.amount - surcharge_in(self) if self.fee_amount else self.amount
            # New cash: tendered defaults to amount if not set
            if not self.tendered:
                self.tendered = self.amount
        elif self._amount_is_changing(kwargs.get('update_fields')):
            # The amount was corrected: what is left to apply moves with it (it stayed at the old one).
            from apps.transactions.services.cash.cash_pending import available_by_journal
            self.available = available_by_journal(self)
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = list({*kwargs['update_fields'], 'available'})
        # Compute change whenever tendered exceeds amount
        if self.tendered > self.amount:
            self.change = self.tendered - self.amount
        if self.gateway_response and self.gateway != 'manual':
            self.gateway_response = self.sanitize_gateway_response(self.gateway_response)
        with transaction.atomic():      # the cash and its ledger, or neither
            super().save(*args, **kwargs)

    def add_audit_entry(self, action: str, details: dict = None):
        """Add an entry to the audit trail. The caller saves: saving metadata alone here made
        a status change in memory look, to the post_save signals, like one on disk — the
        received email went twice."""
        if not self.metadata:
            self.metadata = default_metadata()
        audit_trail = self.metadata.get('audit_trail', [])
        entry = {
            'timestamp': django_now().isoformat(),
            'action': action,
            'details': details or {}
        }
        audit_trail.append(entry)
        self.metadata['audit_trail'] = audit_trail


__all__ = ["Cash"]