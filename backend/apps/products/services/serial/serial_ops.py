"""Serial number reads: by item, customer, vendor and number, a unit's history, warranties due.

A serial changes through its commands (serial_commands.py) and the save door, never here.

Pattern source: WC2 Srl_IssueSale, Srl_RcvrPO, Srl_SalvageSale, Srl_Transaction, Srl_Reference.
"""
from __future__ import annotations

from typing import Optional
from django.utils import timezone
from apps.products.models.serial import Serial


# ---------------------------------------------------------------------------
# Status constants
# ---------------------------------------------------------------------------

STATUS_AVAILABLE = 'available'
STATUS_ISSUED = 'issued'
STATUS_PENDING_SALE = 'pending-sale'
STATUS_REFERENCED = 'referenced'
STATUS_RETURNED = 'returned'
STATUS_SCRAPPED = 'scrapped'
STATUS_IN_SERVICE = 'in-service'


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def list_by_item(item_id: int, *, status: Optional[str] = None) -> list[Serial]:
    """All serials for an item, optionally filtered by status."""
    qs = Serial.objects.filter(item_id=item_id).order_by('-dt_created')
    if status:
        qs = qs.filter(status=status)
    return list(qs)


def search_by_customer(customer_id: int) -> list[Serial]:
    """Find all serials currently issued to a customer."""
    return list(Serial.objects.filter(
        refs__links__customer__contains=[{'id': customer_id}],
        status=STATUS_ISSUED,
    ).order_by('-dt_created'))


def search_by_vendor(vendor_id: int) -> list[Serial]:
    """Find all serials received from a vendor."""
    return list(Serial.objects.filter(
        refs__links__vendor__contains=[{'id': vendor_id}],
    ).order_by('-dt_created'))


def search_by_serial_number(serial_number: str) -> list[Serial]:
    """Find serials by serial number (may return multiple if reused across items)."""
    return list(Serial.objects.filter(
        serial_ida__icontains=serial_number,
    ).order_by('-dt_created'))


def get_history(serial_id: int) -> list[dict]:
    """Full event history for a serial unit: its config.actions, oldest first."""
    serial = Serial.objects.get(pk=serial_id)
    return sorted((serial.config or {}).get('actions', []), key=lambda a: a.get('dt') or 0)


# ---------------------------------------------------------------------------
# Warranty
# ---------------------------------------------------------------------------

def warranty_due(days_ahead: int = 30) -> list[Serial]:
    """Find serials with warranty expiring within N days."""
    now = _now_ms()
    cutoff = now + (days_ahead * 86400000)
    return list(Serial.objects.filter(
        status=STATUS_ISSUED,
        warranty__dt_end__gt=now,
        warranty__dt_end__lte=cutoff,
    ).order_by('warranty__dt_end'))


def warranty_expired() -> list[Serial]:
    """Find issued serials with expired warranty."""
    now = _now_ms()
    return list(Serial.objects.filter(
        status=STATUS_ISSUED,
        warranty__dt_end__gt=0,
        warranty__dt_end__lt=now,
    ).order_by('warranty__dt_end'))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now_ms() -> int:
    return int(timezone.now().timestamp() * 1000)


__all__ = [
    'list_by_item', 'search_by_customer', 'search_by_vendor',
    'search_by_serial_number', 'get_history', 'warranty_due', 'warranty_expired',
    'STATUS_AVAILABLE', 'STATUS_ISSUED', 'STATUS_PENDING_SALE',
    'STATUS_REFERENCED', 'STATUS_RETURNED', 'STATUS_SCRAPPED', 'STATUS_IN_SERVICE',
]
