"""
Serial Number Lifecycle Service — GAP-03

PO receiving creates serial records. Invoice shipping assigns to customer
and starts warranty clock. History lives on the serial in config.actions[].

Entry points for wcapi/manage. The lifecycle itself is the Serial model's
(receive, issue_on_invoice, return_from_customer); these only find or create
the serial and shape the response.
"""
from __future__ import annotations
from typing import Dict, List
from django.db import transaction
from apps.products.models.serial import Serial


def assign_serial_on_ship(
    serial_id: int,
    customer_id: int,
    invoice_id: int = None,
    invoice_line_id: int = None,
    warranty_months: int = 12,
    shelf_life_days: int = None,
    warranty_days: int = None,
) -> Dict:
    """Assign a serial to a customer when shipping on an invoice. Starts the warranty clock.
    warranty_days, when given, is the length exactly and warranty_months is not used.

    Returns: {serial_id, serial_number, status, warranty}
    """
    with transaction.atomic():
        serial = Serial.objects.get(pk=serial_id)
        if warranty_days is None and warranty_months:
            # Twelve months is a year: 365 days, not 12 x 30 = 360 (found 2026-11-30).
            warranty_days = round(warranty_months * 365 / 12)
        if warranty_days:
            serial.warranty = {**(serial.warranty or {}), 'days': int(warranty_days)}
        if shelf_life_days is not None:
            serial.warranty = {**(serial.warranty or {}), 'shelf_life': {'days': int(shelf_life_days)}}
        # A sale changes who holds the unit, not where it is installed (Bill, 2026-12-11). A return
        # does move it, so return_serial writes the site afresh.
        held = serial.site if isinstance(serial.site, dict) else {}
        serial.site = {**{k: held[k] for k in ('geo', 'structure_uuid') if held.get(k)}, 'customer_id': customer_id}
        serial.issue_on_invoice(customer_id, invoice_id, sales_line_ref=invoice_line_id)
    return {
        'serial_id': serial.pk,
        'serial_number': serial.serial_ida,
        'status': serial.status,
        'warranty': serial.warranty or {},
    }


def return_serial(
    serial_id: int,
    reason: str = '',
    return_to_warehouse_id: int = None,
) -> Dict:
    """Process a serial return (RMA).

    Returns: {serial_id, status}
    """
    with transaction.atomic():
        serial = Serial.objects.get(pk=serial_id)
        serial.site = {'warehouse_id': return_to_warehouse_id}
        serial.return_from_customer(invoice_id=serial.sale_link_id('invoice'), notes=reason)
    return {'serial_id': serial.pk, 'status': serial.status, 'waiting_for': Serial.RETURNED_WAITS_FOR}


def get_serial_history(serial_id: int) -> Dict:
    """Complete history: the serial's config.actions[].

    Returns: {serial_id, serial_number, model_ida, status, warranty, site, history: [...]}
    """
    serial = Serial.objects.get(pk=serial_id)
    return {
        'serial_id': serial.pk,
        'serial_number': serial.serial_ida,
        'model_ida': serial.model_ida,
        'status': serial.status,
        'warranty': serial.warranty or {},
        'site': serial.site or {},
        'history': list((serial.config or {}).get('actions', [])),
    }


def find_serials_by_customer(customer_id: int) -> List[Dict]:
    """Serials currently issued to a customer.

    Returns: [{serial_id, serial_number, model_ida, status, warranty}]
    """
    serials = Serial.objects.filter(
        refs__links__customer__contains=[{'id': customer_id}],
        status='issued',
        )
    return [{
        'serial_id': s.pk,
        'serial_number': s.serial_ida,
        'model_ida': s.model_ida,
        'status': s.status,
        'warranty': s.warranty or {},
    } for s in serials]
