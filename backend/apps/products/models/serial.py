from __future__ import annotations

from django.db import models
from apps.core.models.contact import now_ms
from common.models import BaseModel
from .warehouse import Warehouse

DAY_MS = 86_400_000


def stored_dt(serial, branch: dict, name: str, where: str):
    """A serial's stored date, UTC epoch ms, or None when none is set. One that is no such date is refused,
    named: read as none, it would charge a customer for a unit under warranty."""
    from apps.core.services.door import Refused
    from common.schemas.epoch_ms import COACHING, is_epoch_ms
    value = branch.get(name) if isinstance(branch, dict) else None
    if value and not is_epoch_ms(value):
        raise Refused(409, 'serial_date_unreadable', f'Serial {serial.serial_ida}: {where}.{name} {value!r:.60} {COACHING}. '
                      'Correct it, then try again.', {'serial_id': serial.pk, 'field': f'{where}.{name}'})
    return value or None


SERIAL_STATUS_CHOICES = [
    ('available', 'Available'),
    ('received', 'Received'),
    ('reserved', 'Reserved'),
    ('issued', 'Issued'),
    ('returned', 'Returned'),
    ('referenced', 'Referenced'),
    ('warranty', 'Warranty'),
    ('in-service', 'In service'),
    ('damaged', 'Damaged'),
    ('scrapped', 'Scrapped'),
]


def default_serial_config() -> dict:
    """Config schema for Serial -- carries the transaction context.

    WC2 lineage: fields from ItemSerial that track who holds this unit,
    what document moved it, and what it cost. Full words, no codes.
    """
    return {
        # The customer, invoice and order are refs.links (link_entry), not config (2026-11-29).
        "sales_line_ref": None,
        "cost": 0.0,
        "price": 0.0,
        "discount": 0.0,
        "dt_received": None,
        "dt_shipped": None,
        "days_on_plan": 0,
        "floor_plan": {
            "is_active": False,
            "dt_expires": None,
            "plan_line": None,
        },
        "actions": [],
    }


class Serial(BaseModel):
    """One serialized unit of an item.

    WC2 lineage: [ItemSerial] table. Every physical unit with a unique
    serial number gets one record. Status tracks lifecycle from received
    through issued to returned/scrapped. Config carries transaction
    context (who holds it, what document moved it, cost/price at time
    of transaction). config.actions[] records every state change with full
    sentence descriptions (log_action).

    Does NOT inherit ItemLinkedBase — serials have independent lifecycles.
    A physical unit exists regardless of whether the catalog item is
    discontinued. item_id is a value (BigIntegerField), not a FK.
    Users must clean up serials separately from item records.
    """

    # Value, not FK — serial survives item deletion/discontinuation.
    item_id = models.BigIntegerField(null=True, blank=True, db_index=True,
        help_text="Item id (value, not FK — serial survives item deletion)")
    item_ida = models.CharField(max_length=120, blank=True, db_index=True, help_text="Item identifier (copied from parent item for fast lookup)")
    description = models.CharField(max_length=255, blank=True, help_text="Description of this specific unit")

    serial_ida = models.CharField(max_length=120, unique=False, help_text="Serial number as printed on the unit")
    model_ida = models.CharField(max_length=120, blank=True, db_index=True, help_text="Model number or variant identifier")
    warranty = models.JSONField(default=dict, blank=True, help_text="Warranty details: days, dt_start, dt_end, terms")
    # status — inherited from CoreModel
    site = models.JSONField(default=dict, blank=True, help_text="Current location: warehouse code, bin, zone, geo")
    inventory_layer = models.ForeignKey(
        'products.InventoryLayer', on_delete=models.SET_NULL,
        null=True, blank=True, related_name="serials", db_column='inventorylayer_id',
    )
    config = models.JSONField(default=default_serial_config, blank=True, help_text="Transaction context: customer, vendor, document refs, cost/price, floor plan")
    qr_code = models.CharField(max_length=255, blank=True, db_index=True, help_text="QR or barcode value if different from serial_ida")

    @property
    def ida(self):
        return str(self.pk)

    @property
    def item_ida_value(self):
        return self.item_ida or str(self.pk)

    @property
    def description_value(self):
        return self.description or f"Serial {self.serial_ida} ({self.model_ida}) [{self.status}]"

    def log_action(self, action: str, doc_type: str = '', doc_id: int | None = None,
                   notes: str = '', cost: float | None = None, price: float | None = None,
                   discount: float | None = None, by: str = '', org_id: int | None = None,
                   status_before: str | None = None):
        """Append action to config.actions[]: the serial carries its own history (the one
        history since SerialLog was removed, Bill 2026-10-28). Callers change the status before
        they log, so a caller that knows the old status passes it as status_before."""
        entry = {
            'action': action,
            'dt': now_ms(),
            'status_before': status_before if status_before is not None else self.status,
            'status_after': self.status,
        }
        if doc_type:
            entry['doc_type'] = doc_type
        if doc_id is not None:
            entry['doc_id'] = doc_id
        if org_id is not None:
            entry['org_id'] = org_id
        if notes:
            entry['notes'] = notes
        if cost is not None:
            entry['cost'] = cost
        if price is not None:
            entry['price'] = price
        if discount is not None:
            entry['discount'] = discount
        if by:
            entry['by'] = by

        cfg = self.config or default_serial_config()
        cfg.setdefault('actions', []).append(entry)
        self.config = cfg
        self.save(update_fields=['config'])

    def receive(self, cost: float = 0.0, warranty_days: int = 0, warehouse_id=None, notes: str = ''):
        """Received into stock. The vendor and purchase are refs.links, written when the serial is
        born under them (`new` with a parent, 2026-11-30); the receipt's line is refs.source."""
        cfg = self.config or default_serial_config()
        cfg['cost'] = cost
        cfg['dt_received'] = now_ms()
        self.config = cfg
        self.status = 'received'
        if warehouse_id:
            self.site = {**(self.site or {}), 'warehouse_id': warehouse_id}
        if warranty_days:
            self.warranty = {
                'days': warranty_days,
                'dt_start': None,
                'dt_end': None,
            }
        self.save()
        purchase = ((self.refs or {}).get('links') or {}).get('purchase') if isinstance(self.refs, dict) else None
        self.log_action('Received on purchase order' if purchase else 'Received', doc_type='purchase' if purchase else '',
                        doc_id=purchase[0]['id'] if purchase else None, cost=cost, notes=notes, status_before='')

    #: The sale-side links a serial carries, in refs.links the standard way (link_entry).
    SALE_LINKS = (('customer', 'orgs', 'Customer'), ('invoice', 'transactions', 'Invoice'),
                  ('order', 'transactions', 'Order'))

    def set_sale_links(self, **ids) -> None:
        """refs.links.<bucket> = [link_entry(record)] for each id given; None clears the bucket.
        In memory; the caller saves."""
        from django.apps import apps as dj_apps
        from common.denorm_registry import link_entry
        refs = dict(self.refs) if isinstance(self.refs, dict) else {}
        links = dict(refs.get('links') or {})
        for bucket, app, model in self.SALE_LINKS:
            if bucket not in ids:
                continue
            record_id = ids[bucket]
            record = dj_apps.get_model(app, model).objects.filter(pk=record_id).first() if record_id else None
            if record is None:
                links.pop(bucket, None)
            else:
                links[bucket] = [link_entry(record, bucket)]
        refs['links'] = links
        self.refs = refs

    def sale_link_id(self, bucket: str):
        """The id a sale-side link names, or None."""
        refs = self.refs if isinstance(self.refs, dict) else {}
        entries = (refs.get('links') or {}).get(bucket) or []
        return entries[0].get('id') if entries and isinstance(entries[0], dict) else None

    #: The words of its history (config.actions) that line_serials reads to know a unit never left for good.
    RECEIVED, ISSUED, MADE_AVAILABLE = 'Received', 'Issued in invoice', 'Made available'

    def make_available(self, notes: str = ''):
        """Put into available inventory after inspection or return processing, or because the invoice line that
        shipped it gave it up. In stock, nobody has it: the sale's links and the customer on its site both go
        (the site kept the customer and the links did not: browser walk 2026-12-30, defect 23)."""
        cfg = self.config or default_serial_config()
        self.set_sale_links(customer=None, invoice=None, order=None)
        if isinstance(self.site, dict) and 'customer_id' in self.site:
            self.site = {k: v for k, v in self.site.items() if k != 'customer_id'}
        cfg['sales_line_ref'] = None
        cfg['dt_shipped'] = None
        cfg['days_on_plan'] = 0
        self.config = cfg
        self.status = 'available'
        # In stock, no clock runs: the terms stay (days), the dates the sale wrote do not (issue_on_invoice writes them again).
        warranty = dict(self.warranty) if isinstance(self.warranty, dict) else {}
        if warranty:
            warranty.pop('started_by', None)
            warranty.update(dt_start=None, dt_end=None)
            if isinstance(warranty.get('shelf_life'), dict):
                warranty['shelf_life'] = {k: v for k, v in warranty['shelf_life'].items() if k not in ('dt_start', 'dt_end')}
            self.warranty = warranty
        self.save()
        self.log_action(self.MADE_AVAILABLE, notes=notes)
        from apps.transactions.services import line_contacts
        line_contacts.write_serial(self, [])       # back in stock: nobody holds it

    def reserve_for_order(self, customer_id, order_id, sales_line_ref=None, price: float = 0.0, discount: float = 0.0):
        """Reserve for a sales order (not yet shipped)."""
        cfg = self.config or default_serial_config()
        self.set_sale_links(customer=customer_id, order=order_id)
        cfg['sales_line_ref'] = sales_line_ref
        cfg['price'] = price
        cfg['discount'] = discount
        self.config = cfg
        self.status = 'reserved'
        self.save()
        self.log_action('Reserved for order', doc_type='order', doc_id=order_id)

    #: The shelf life: days from our sale in which the customer places the unit, when the unit
    #: names none (Bill, 2026-12-01: "should we call it 'shelf_life'? {days, dt_start, dt_end}").
    #: A placeholder until Bill sets the company's figure.
    SHELF_LIFE_DAYS = 90

    def issue_on_invoice(self, customer_id, invoice_id, sales_line_ref=None, price: float = 0.0, cost: float | None = None, discount: float = 0.0):
        """Issue (ship) on invoice. The unit's cost is its own, what it was received at: a sale that names none
        leaves it (it was set to 0, and a unit that came back from a voided invoice had lost it: defect 23)."""
        now = now_ms()
        cfg = self.config or default_serial_config()
        self.set_sale_links(customer=customer_id, invoice=invoice_id)
        cfg['sales_line_ref'] = sales_line_ref
        cfg['price'] = price
        if cost is not None:
            cfg['cost'] = cost
        cfg['discount'] = discount
        cfg['dt_shipped'] = now
        # Calculate days on plan
        dt_received = stored_dt(self, cfg, 'dt_received', 'config')
        if dt_received:
            cfg['days_on_plan'] = (now - dt_received) // DAY_MS
        self.config = cfg
        self.status = 'issued'
        # Start warranty
        warranty = self.warranty or {}
        warranty_days = warranty.get('days', 0)
        if warranty_days:
            # A warranty period and a shelf life (Bill, 2026-12-01). The shelf life runs from our
            # sale: the time the customer has to place the unit with its own customer. The
            # warranty starts at that placement (serial~assign). Not placed in time, it starts
            # when the shelf life ends. So the dates written here are the latest it can run.
            shelf = warranty.get('shelf_life') if isinstance(warranty.get('shelf_life'), dict) else {}
            shelf_days = int(shelf.get('days', self.SHELF_LIFE_DAYS))
            start = now + shelf_days * DAY_MS
            warranty.update(shelf_life={'days': shelf_days, 'dt_start': now, 'dt_end': start},
                            dt_start=start,
                            dt_end=start + int(warranty_days) * DAY_MS,
                            started_by='shelf-life' if shelf_days else 'sale')
            self.warranty = warranty
        self.save()
        self.log_action(self.ISSUED, doc_type='invoice', doc_id=invoice_id)
        # The people the line names (its warranty holder) are this unit's too (readme 109 P6).
        from apps.transactions.services import line_contacts
        line_contacts.onto_serial(self, sales_line_ref)

    #: What a returned unit waits for (2026-11-29: a return is not put back on the shelf unchecked;
    #: Bill to rule what makes it available again, and who may).
    RETURNED_WAITS_FOR = 'inspection: a returned unit is not sold again until it is inspected'

    def return_from_customer(self, invoice_id=None, notes: str = ''):
        """Return from customer. Moves to returned status pending inspection."""
        self.status = 'returned'
        self.save()
        self.log_action('Returned from customer', doc_type='invoice', doc_id=invoice_id,
                        notes='; '.join(p for p in (notes, f'waiting for {self.RETURNED_WAITS_FOR}') if p))

    def mark_damaged(self, notes: str = ''):
        """Mark as damaged -- not available for sale."""
        self.status = 'damaged'
        self.save()
        self.log_action('Marked as damaged', notes=notes)

    def scrap(self, notes: str = ''):
        """Write off -- end of life for this unit."""
        self.status = 'scrapped'
        self.save()
        self.log_action('Scrapped', notes=notes)

    def reference_to_document(self, doc_type: str, doc_id: int):
        """Link to a document without physical movement."""
        self.status = 'referenced'
        self.save()
        self.log_action(f'Referenced in {doc_type}', doc_type=doc_type, doc_id=doc_id)
