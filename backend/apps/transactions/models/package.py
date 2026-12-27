"""Package: one physical package, a box, an envelope or a tube (Bill, 2026-12-26)."""
from django.db import models

from common.models import BaseModel

#: status. open: being filled, on no invoice. closed: its goods were invoiced. shipped and delivered: the
#: carrier has it, then the customer. void: it holds nothing any more, and its record stays.
OPEN, CLOSED, SHIPPED, DELIVERED, VOID = STATUSES = ('open', 'closed', 'shipped', 'delivered', 'void')
#: What goods are packed in. A pallet is not one: pallets are another tool's (Bill, Q736).
KINDS = ('box', 'envelope', 'tube')


def default_contents() -> dict:
    return {'items': []}


class Package(BaseModel):
    """What went in one package, what it weighs, where it went and what the carrier has done with it.

    Packing is To Invoice with a weigh-and-count check (order~pack): closing a package sends its
    quantities through order~to_invoice, and it carries that invoice's id. It holds lines of one order.
    It outlives its documents, as a payment does: when its invoice is deleted the goods are the order's
    again, and the package is void with ``invoice_id`` 0.

    The ids are values, not foreign keys, so no delete cascades into it. 0 is none. The columns are
    indexes; the JSON is the record, described in package_pydantic.py. Not stored, because each can be
    computed: whether it is invoiced (``invoice_id`` > 0), how much of an order line is packed, and how
    many packages a document has.

    Every change but to comments, tags and links is a command's: order~pack, package~tracking,
    package~insure, package~void (services/fulfillment/packages.py).
    """

    kind = models.CharField(max_length=20, default='box', choices=[(k, k) for k in KINDS],
                            help_text="What the goods are packed in: box, envelope or tube")
    customer_id = models.BigIntegerField(default=0, db_index=True, help_text="The org it is going to (value, not a foreign key)")
    order_id = models.BigIntegerField(default=0, db_index=True, help_text="The order it was packed from")
    invoice_id = models.BigIntegerField(default=0, db_index=True,
                                        help_text="The invoice its goods are on; 0 until invoiced, or after that invoice is deleted")
    connection_id = models.BigIntegerField(default=0, db_index=True, help_text="The carrier Connection used; 0 when none")
    carrier = models.CharField(max_length=80, blank=True, default='', help_text="The ship_via code, as on the document")
    service = models.CharField(max_length=80, blank=True, default='', help_text="The carrier's service level, as on the document")
    tracking = models.CharField(max_length=120, blank=True, default='', db_index=True, help_text="The carrier's number")
    dt_packed = models.BigIntegerField(default=0, db_index=True, help_text="Epoch ms UTC when it was closed; 0 = not yet")
    dt_shipped = models.BigIntegerField(default=0, db_index=True, help_text="Epoch ms UTC when it left; 0 = not yet")
    dt_delivered = models.BigIntegerField(default=0, db_index=True, help_text="Epoch ms UTC when it was delivered; 0 = not yet")
    contents = models.JSONField(default=default_contents, blank=True, help_text="items: what is in it, by order line")
    measure = models.JSONField(default=dict, blank=True, help_text="Weights and sizes")
    ship_to = models.JSONField(default=dict, blank=True, help_text="Where this package went, frozen when it is closed")
    label = models.JSONField(default=dict, blank=True, help_text="The shipping label's life; no key or token is kept here")
    insurance = models.JSONField(default=dict, blank=True, help_text="Whether, and for how much, it is insured, and any claim")
    costs = models.JSONField(default=dict, blank=True, help_text="What the carrier charged us, the insurance premium among it")
    events = models.JSONField(default=list, blank=True, help_text="Tracking events, as the carrier reports them")

    class Meta:
        indexes = [models.Index(fields=['order_id', 'status'], name='idx_package_order_status')]

    def check_groups(self) -> None:
        """Each JSON column whole, in its schema's shape; refused when it is not (package_pydantic.GROUPS)."""
        from .package_pydantic import GROUPS, PackageEvent
        for name, schema in GROUPS.items():
            setattr(self, name, schema.model_validate(getattr(self, name) or {}).model_dump())
        self.events = [PackageEvent.model_validate(event).model_dump() for event in self.events or []]

    def save(self, *args, **kwargs):
        self.check_groups()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"package {self.ida or self.pk}"
