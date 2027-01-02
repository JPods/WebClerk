from __future__ import annotations
from django.db import models, transaction
from .base_line_model import BaseExecLineModel


class PurchaseLine(BaseExecLineModel):
    # The header's vendor on every line, so vendors-by-item is a one-table question (Bill,
    # 2026-09-23). A value stamped from the purchase on save and cascaded — never entered.
    vendor_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                       help_text="Record number of the vendor. WebClerk copies it from the purchase")
    HEADER_PARTY_FIELDS = ('vendor_id',)
    purchase = models.ForeignKey(
        "transactions.Purchase",
        related_name="lines",
        on_delete=models.CASCADE,
        help_text="The purchase this line is on",
    )

    def __str__(self):
        return f"PurchaseLine {self.id} on purchase {self.purchase_id}"

    class Meta:
        db_table = "purchase_lines"

    def save(self, *args, **kwargs):
        """One whose goods came in is not cut below them, nor made another item (services/reversal.refuse_line). Judged on
        what was stored, after the line has settled its own quantity; a refusal takes the save back."""
        from apps.transactions.services import reversal
        was = getattr(self, '_loaded', None)
        with transaction.atomic():
            result = super().save(*args, **kwargs)
            if was:
                reversal.refuse_line(self, was, self._held_values())
        return result

    @property
    def parent(self):
        """Alias for the FK to parent transaction (uniform across all line types)."""
        return self.purchase

    @property
    def parent_id_value(self):
        """Raw FK id value for serialization."""
        return self.purchase_id


__all__ = ["PurchaseLine"]