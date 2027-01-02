from decimal import Decimal
from django.db import models, transaction
from django.utils import timezone
from typing import Callable, Dict, Any
from common.models import BaseModel
from apps.core.services.door import Refused
from apps.transactions.models import journal_lock
from apps.transactions.models.document_level import LinesFollowLevel
from apps.transactions.models.hard_delete import HardDeleteOnly
from apps.transactions.choices import (
    TRANSACTION_PARENT_MODEL_CHOICES,
    TRANSACTION_STATUS_CHOICES,
)
# FK-first: use proper ForeignKey for all entity references.
# .refs JSON is a denormalized cache updated by Celery, not the source of truth.


def default_prefs() -> Dict[str, Any]:
    return {
        "locale": "",
    }

def default_totals() -> Dict[str, Any]:
    # Header-level searchable totals (designed for frequent filtering).
    # Keep keys flat for common query patterns and indexability.
    return {
        "amount": 0,        # Σ line totals.amount: goods after discounts, before tax/ship/other
        "discount": 0,      # header discount amount
        "taxable": 0,       # Σ amounts of lines with a tax rate > 0
        "tax": 0,           # sales tax amount
        "shipping": 0,      # shipping/handling charged to customer
        "other": 0,         # misc charges
        "total": 0,         # grand total customer-facing
        "cost": 0,          # total cost (for margin compute)
        "margin": 0,        # total - cost
        "margin_pc": 0,     # (margin / total)*100 (safe on total>0)
        "received": 0,      # cash_entries received (for invoices)
        "balance": 0,       # total - received (for invoices)
    }


def default_cost() -> Dict[str, Any]:
    return {
        "line_sum_goods": None,
        "line_sum_tax": None,
        "line_sum_shipping": None,
        "line_sum_handling": None,
        "handling": None,
        "freight": None,
        "tax_rate": None,
        "tax": None,
        "commissions": None,
        "total": None
        }


def default_finance() -> Dict[str, Any]:
    return {
        "sales_tax_id": 0,
        "sales_tax_name": "",
        "sales_tax_rate": None,
        "sales_tax": None,
        "cost_tax_id": 0,
        "cost_tax_name": "",
        "cost_tax_rate": None,
        "cost_tax": None,
        "tax_subtotal": None,
        "tax_pc":None,
        "collection_expense": None,
        "exchange_expense": None
    }


def default_tax() -> Dict[str, Any]:
    """Header-level tax — matches TransactionTax schema."""
    return {
        "sales_rate": None,
        "sales": None,
        "cost_rate": None,
        "cost": None,
        "shipping": None,
        "tax_service_id": 0,
    }


## QQQ keep separate, move history to .metadata.history
def default_action() -> Dict[str, Any]:
    return {
        "action_next":{"who":"","when":0,"what":""}
    }

# tracks the how we got this transaction and where it was resolved
# mostly at the transaction level unless split across multiple entities
def default_transaction_flow() -> Dict[str, Any]:
    return {
        #QQQ change to parent move to refs??
        "source": [{"type": "", "id": 0}],
        # QQQ add children may be PO
        "children": [{"type": "", "id": 0}]
        # "destination": [{"type": "", "id": 0}]
    }

def default_source() -> Dict[str, Any]:
    return {
        "campaign_id": 0,
        "campaign_name": "",
        "catalog_id": 0,
        "vendor_id": 0,
        "manufacturer_id": 0
    }


def default_shipping() -> Dict[str, Any]:
    """Shipping envelope — a document's carrier, costs, weight and shipment status.

    What went in which package (WC2 LoadTag and LoadItem) is a Package record: models/package.py.
    """
    return {
        "status": "",                # "" | partial | shipped | delivered
        "carrier": "",               # UPS, FedEx, USPS, freight, etc.
        "carrier_account": "",       # carrier account number (3rd party billing)
        "service": "",               # Ground, 2Day, NextDay, etc.
        "ship_to": {},               # snapshot of shipping address at time of ship
        "costs": {                   # header-level shipping cost summary
            "freight": 0.0,          # base carrier freight
            "fuel_surcharge": 0.0,
            "insurance": 0.0,
            "handling": 0.0,
            "estimated": 0.0,        # pre-ship estimate
            "actual": 0.0,           # what we paid the carrier
            "customer": 0.0          # what we charge the customer (→ totals.shipping)
        },
        "weight": {                  # header-level weight summary
            "gross": 0.0,
            "unit": "lbs"
        },
        "dt_shipped": "",            # epoch ms UTC — when last package shipped
        "dt_delivered": "",          # epoch ms UTC — carrier delivery confirmation
        "notes": ""
    }


class TransactionBaseModel(HardDeleteOnly, LinesFollowLevel, BaseModel):
    """Abstract Django base for transaction headers.

    Minimal fields only; JSON envelopes and lifecycle come from common.BaseModel.

    Totals: ONE engine — recalculate_totals() in services/totals.py.
    JSON is the source of truth. Denormalized total/balance are indexes into it.
    """

    def update_sell_cost_totals(self, persist: bool = True) -> dict:
        """Recompute all totals from line data using the single totals engine.

        JSON is computed from line data. Display values are projections of JSON.
        Never the reverse.
        """
        from apps.transactions.services.pricing.totals_compute import recalculate_totals
        model_name = self._meta.model_name
        # recalculate_totals always persists — persist param is accepted but
        # currently ignored (TODO: add dry_run mode to recalculate_totals)
        result = recalculate_totals(self.pk, model_name)
        self.refresh_from_db(fields=['totals'])
        return result

    STATUS_PLANNED = "planned"
    STATUS_SIGNOFF_REQUEST = "signoff-request"
    STATUS_RELEASED = "released"
    STATUS_IN_PROGRESS = "in-progress"
    STATUS_HOLD = "on-hold"
    STATUS_COMPLETE = "complete"
    STATUS_CANCELED = "canceled"
    STATUS_CHOICES = TRANSACTION_STATUS_CHOICES

    PARENT_MODEL_CHOICES = TRANSACTION_PARENT_MODEL_CHOICES
    # total and balance removed — read from totals JSON envelope (PJPV)
    # Functional indexes on totals->>'total' and totals->>'balance' handle queries.
    # Counter for the next line_number to assign to new lines (increments by 10)
    line_increment = models.IntegerField(default=10,
        help_text="Number the next new line will get. WebClerk counts up by 10 to leave room between lines")
    # status — inherited from CoreModel
    priority = models.CharField(max_length=32, blank=True, null=True,
        help_text="How urgent the document is: low, medium, high or urgent. Starts from the customer or vendor and can be changed")
    dt_needed = models.BigIntegerField(blank=True, null=True, db_index=True, help_text="When the goods or work are needed, UTC milliseconds")
    ship_via = models.CharField(max_length=50, blank=True, null=True, help_text="How the goods are to be shipped, such as UPS or FedEx. Starts from the customer or vendor and can be changed")
    # Commission orders routed by manufacturer (refs.links.manufacturer[].commission_based=True)
    is_commission = models.BooleanField(default=False, db_index=True, help_text="Marks a document placed by a manufacturer on which the company earns commission")
    # FK-first: proper ForeignKey references to OrgBase and Contact.
    # db_column keeps same column name so existing data is preserved.
    customer = models.ForeignKey(
        'orgs.OrgBase', on_delete=models.SET_NULL,
        blank=True, null=True, db_index=True,
        db_column='customer_id', related_name='%(class)s_as_customer',
        help_text="The customer the document is for",
    )

    manufacturer = models.ForeignKey(
        'orgs.OrgBase', on_delete=models.SET_NULL,
        blank=True, null=True, db_index=True,
        db_column='manufacturer_id', related_name='%(class)s_as_manufacturer',
        help_text="The manufacturer the document concerns, if any",
    )
    vendor = models.ForeignKey(
        'orgs.OrgBase', on_delete=models.SET_NULL,
        blank=True, null=True, db_index=True,
        db_column='vendor_id', related_name='%(class)s_as_vendor',
        help_text="The vendor the document is with",
    )
    # parent_id is polymorphic (parent_model discriminator) — keep as integer
    parent_id = models.BigIntegerField(blank=True, null=True, db_index=True, help_text="Record number of the document this one was made from")
    parent_model = models.CharField(max_length=20, choices=PARENT_MODEL_CHOICES, blank=True, null=True, db_index=True, help_text="Kind of document this one was made from, such as quote or order")

    contact = models.ForeignKey(
        'core.Contact', on_delete=models.SET_NULL,
        blank=True, null=True,
        db_column='contact_id', related_name='%(class)s_as_contact',
        help_text="The person at the customer or vendor this document is for",
    )
    attention = models.CharField(max_length=255, blank=True, null=True,
        help_text="Name of the person this document is addressed to. Starts from the customer or vendor and can be changed")  # scalar index for search

    # Denormalized counterparty snapshot — company identity (from OrgBase) + contact
    # (their contact details are in the party block — readme 109 P4). Populated on save via
    # _populate_company_snapshot(). Schema: TransactionParty (transaction_envelopes.py).
    company = models.JSONField(default=dict, blank=True,
        help_text="Who the document is with: record number, account code, name, and whether it is a person. Copied by WebClerk on save")

    # Party-keyed communication aspects (bill_to / ship_to) — PJPV source of truth
    addresses = models.JSONField(default=dict, blank=True,
        help_text="Bill-to and ship-to addresses on this document. Changing them here does not change the customer or vendor")
    emails = models.JSONField(default=dict, blank=True, help_text="Bill-to and ship-to email addresses on this document")
    phones = models.JSONField(default=dict, blank=True, help_text="Bill-to and ship-to phone numbers on this document")

    price_level = models.CharField(max_length=30, blank=True, default='retail',
        help_text="Price level used to price the lines: retail, wholesale, distributor or sample. Starts from the customer")
    terms = models.CharField(max_length=30, blank=True, null=True,
        help_text="Code of the payment terms, such as N30 or COD. Empty uses the company's usual terms")  # a Term ida (N30, 2pct10N30, COD); empty = company default

    conditions_id = models.IntegerField(blank=True, null=True,
        help_text="Record number of the conditions of sale. WebClerk copies it to documents made from this one and does nothing else with it")
    conditions_description = models.CharField(max_length=255, blank=True, null=True,
        help_text="Conditions of the document, printed on it")

    # Journalizing lock — 0 means editable, non-zero epoch ms means locked (GL has this data)
    dt_journaled = models.BigIntegerField(default=0, db_index=True,
        help_text="When the document was posted to the ledger, UTC milliseconds. 0 means not posted; once posted, its money cannot be changed")

    cost = models.JSONField(default=dict, blank=True, null=True,
        help_text="Cost figures for the whole document. WebClerk does not fill them in: the cost is in totals")  # new: { sell:{...}, cost:{...}, margin:{...} }
    # Header-level cached totals for quick filtering and reporting. Persisted so
    # services that compute totals can save results for queries and UI display.
    totals = models.JSONField(default=default_totals, blank=True, null=True,
        help_text="What the document adds up to: goods, discount, tax, shipping, total, cash and balance. WebClerk works it out from the lines")
    # Document-level inputs the totals engine spreads over the lines by amount:
    # discount_percent, discount_amount, shipping, other (landed costs).
    allocations = models.JSONField(default=dict, blank=True, null=True,
        help_text="Discounts and charges entered for the whole document, which WebClerk divides over the lines")
    finance = models.JSONField(default=dict, blank=True, null=True,
        help_text="Tax area, tax rate and exchange rate for the document")
    commission = models.JSONField(default=dict, blank=True, null=True,
        help_text="Commission on the document: who earns it and how much. WebClerk works it out from the lines")
    flow = models.JSONField(default=dict, blank=True, null=True,
        help_text="Documents split off or made for production from this one. See parent for the document it was made from")
    source = models.JSONField(default=dict, blank=True, null=True,
        help_text="Details of where the sale came from. WebClerk does not fill them in: see source name")
    # Simple source attribution — one dropdown value, low friction for users.
    # Dropdown options come from bootstrap select list 'source_attribution'.
    # The .source JSON above carries rich campaign data for sophisticated tracking.
    source_name = models.CharField(max_length=80, blank=True, default='', db_index=True,
        help_text="What brought the sale, such as Referral, Walk-in, Trade Show or the name of a campaign")
    # pulled from .refs to track related entities without FK constraints; updated by Celery tasks on save
    actions = models.JSONField(default=dict, blank=True, null=True,
        help_text="A note of the next step on the document. WebClerk does not fill it in; to-dos are Action records")
    # What happened to this record: cash applications, adjustments, and anything else a
    # person did to it. Appended by the pending applier in the same apply that moves the
    # money, never rewritten — the ledger is the water level, these are what moved it
    # (Bill, 2026-09-20: "We can have .events... the current event form is ledger records").
    events = models.JSONField(default=list, blank=True,
        help_text="What happened to this document, oldest first. WebClerk adds to it; no one edits it")
    shipping = models.JSONField(default=default_shipping, blank=True, null=True,
        help_text="How the goods are shipped: carrier, service, where to and how far along")

    # FK columns that must be NULL (not 0) when empty.  Zero would violate
    # the foreign-key constraint; negative values are never valid.
    _FK_COLUMNS = ("customer_id", "vendor_id", "manufacturer_id", "contact_id")

    def _assert_not_journalized(self, update_fields=None) -> None:
        """Refuse a save that changes what journalizing locked (journal_lock.py says what that is)."""
        # The lock is the STORED dt_journaled, never the incoming value: a request that
        # sets the mark to 0 must not unlock the save that carries it (C2-01).
        self._posted_company = None
        if self._state.adding or self.pk is None:
            return
        fields = journal_lock.locked_on(type(self), journal_lock.DOCUMENT)
        if update_fields is not None:
            fields = [f for f in fields if f in update_fields or f'{f}_id' in update_fields]
        columns = journal_lock.columns(type(self), fields)
        stored = type(self).objects.filter(pk=self.pk, dt_journaled__gt=0).values('company', *columns).first()
        if not stored:
            return
        # Read whatever the save names: a posted document keeps the name it was posted with (Bill, Q798).
        self._posted_company = stored.pop('company')
        changed = journal_lock.changed(stored, self, columns)
        if changed:
            raise JournalizedLockError(getattr(self, 'ida', None) or self.pk, changed)

    def save(self, *args, **kwargs):
        self._assert_not_journalized(kwargs.get('update_fields'))
        self._stamp_completed(kwargs)

        # Normalise bad FK values: 0 / negative → None (NULL).
        for col in self._FK_COLUMNS:
            val = getattr(self, col, None)
            if val is not None and int(val) <= 0:
                setattr(self, col, None)

        # Populate company snapshot from linked OrgBase if not already set or if FK changed
        self._populate_company_snapshot()

        with transaction.atomic():      # the document and what its save writes (its ledger, its lines' party)
            super().save(*args, **kwargs)
            self._cascade_parties_to_lines()

    def _stamp_completed(self, kwargs) -> None:
        """dt_completed is when the document reached a terminal status (complete, canceled, paid,
        void): stamped once on the way in, cleared on the way out (Q528, Bill 2026-12-23). The
        server writes it; no payload does (save.py SERVER_KEPT_LEAVES). A save limited to certain
        fields that moves the status carries dt_completed with it."""
        from apps.transactions.services.validate_status import TERMINAL
        done = (self.status or '') in TERMINAL
        if done == bool(self.dt_completed):
            return
        self.dt_completed = int(timezone.now().timestamp() * 1000) if done else 0
        fields = kwargs.get('update_fields')
        if fields is not None:
            kwargs['update_fields'] = list(dict.fromkeys([*fields, 'dt_completed']))

    def _cascade_parties_to_lines(self) -> None:
        """A header's customer, rep or vendor is its lines' too: when it changes, one update
        brings every line into agreement (Bill, 2026-09-23). Lines that already agree are
        not touched."""
        lines = getattr(self, 'lines', None)
        if lines is None or not hasattr(lines, 'model'):
            return
        fields = getattr(lines.model, 'HEADER_PARTY_FIELDS', ())
        if not fields or self.pk is None:
            return
        values = {field: getattr(self, field, None) for field in fields}
        lines.exclude(**values).update(**values)

    def company_identity(self):
        """Who the document's counterparty is now, as ``company`` keeps it; None where it has none."""
        buys = self._meta.model_name in ('purchase', 'receipt')
        org = None
        for party in (('vendor', 'customer') if buys else ('customer', 'vendor')):
            if getattr(self, f'{party}_id', None):
                try:
                    org = getattr(self, party)
                except Exception:
                    org = None
                if org:
                    break
        if not org:
            return None
        return {'id': org.id, 'ida': org.ida or '', 'name': org.company or '',
                'is_individual': bool(getattr(org, 'is_individual', False))}

    def _populate_company_snapshot(self):
        """``company`` = who the document's counterparty is: identity only (readme 109 P4).

        The counterparty is the party the table names for this document (the vendor on a
        purchase or receipt, else the customer). Their contact details live in the party
        block, filled when the party is picked (services/party_fill) — not here.
        A posted document keeps the name it was posted with (Bill, Q798); an unposted one takes a new
        name here, and when its party is renamed (services/party_rename).
        (The field's help_text still lists the old keys: changing it is a schema migration
        on six tables for a comment.)
        """
        if self._posted_company:
            self.company = self._posted_company
            return
        identity = self.company_identity()
        if identity and self.company != identity:
            self.company = identity

    # ── Read-only properties — replaced scalar shadow fields ────────
    # These read from the JSON envelope or FK relationships.
    # Used by admin list_display and serializers.

    @property
    def total(self):
        t = self.totals if isinstance(self.totals, dict) else {}
        val = t.get('total')
        return Decimal(str(val)) if val is not None else None

    @property
    def balance(self):
        t = self.totals if isinstance(self.totals, dict) else {}
        val = t.get('balance')
        return Decimal(str(val)) if val is not None else None

    # company property removed — replaced by company JSONField (2026-09-05)
    # Schema: TransactionParty — {id, ida, name, is_individual}

    @property
    def company_name(self):
        """Read-only convenience: company.name from the JSON snapshot."""
        c = self.company if isinstance(self.company, dict) else {}
        return c.get('name', '')

    def _counterparty(self, aspect: str, key: str) -> str:
        """One value of the document's counterparty block (bill_to on a sale, vendor on a
        purchase — common/schemas/aspects.DOCUMENT_PARTIES). The block is the one home of the
        counterparty's contact details (readme 109 P4)."""
        from common.schemas.aspects import counterparty_role
        role = counterparty_role(self._meta.model_name)
        blocks = getattr(self, aspect, None)
        block = blocks.get(role) if role and isinstance(blocks, dict) else None
        return (block.get(key) or '') if isinstance(block, dict) else ''

    @property
    def address_full(self):
        return self._counterparty('addresses', 'full_address')

    @property
    def email(self):
        return self._counterparty('emails', 'email')

    @property
    def phone(self):
        return self._counterparty('phones', 'number')

    class Meta:
        abstract = True


class JournalizedLockError(Refused, ValueError):
    """An attempt to change what a journalized document locks: a refusal, by whatever path it came."""

    def __init__(self, label, keys):
        self.keys = list(keys)
        super().__init__(409, 'journalized',
                         f"{label} is journalized: {', '.join(self.keys)} cannot change. "
                         f"Correct it with an amending document (a return line or credit, an adjustment "
                         f"invoice, an inventory adjustment (a count workorder)); unjournalizing is a counted command with a reason. "
                         f"Cash, comments and operational fields are not locked.", {'fields': self.keys})
