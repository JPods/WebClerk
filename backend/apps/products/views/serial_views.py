"""Serial number API endpoints.

WC2 never implemented WCapi for serials — we built it first in WC3.
All operations go through serial_services.py.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, cast
from apps.core.permissions import IsOperations  # any login reached these (2026-11-29)
from rest_framework.views import APIView
from rest_framework import status, permissions
from django.shortcuts import get_object_or_404
from apps.products.models.serial import Serial
from apps.products.models.item import Item
from apps.products.services.serial import serial_ops as svc
from common.api_responses import api_response
from drf_spectacular.utils import extend_schema, OpenApiParameter, inline_serializer
from rest_framework import serializers


class SerialListByItemView(APIView):
    """List all serials for an item, optionally filtered by status."""
    permission_classes = [IsOperations]

    @extend_schema(
        operation_id="products_serial_list_by_item",
        parameters=[
            OpenApiParameter(name='status', description='Filter by status (available, issued, etc.)', required=False, type=str),
        ],
    )
    def get(self, request, item_id: int):
        get_object_or_404(Item, pk=item_id)
        status_filter = request.query_params.get('status')
        serials = svc.list_by_item(item_id, status=status_filter)
        data = [{
            'id': s.id, 'serial_ida': s.serial_ida, 'model_ida': s.model_ida,
            'status': s.status, 'item_ida': s.item_ida, 'description': s.description,
            'warranty': s.warranty, 'config': s.config,
            'refs': s.refs, 'site': s.site,
        } for s in serials]
        return api_response(data={'results': data, 'total': len(data)})


class SerialReceiveView(APIView):
    """Receive a serialized unit on a PO."""
    permission_classes = [IsOperations]

    @extend_schema(operation_id="products_serial_receive")
    def post(self, request, item_id: int):
        from apps.core.services.door import Actor, Refused
        from apps.products.services.serial.serial_receive import receive_unit
        get_object_or_404(Item, pk=item_id)
        d = request.data
        from apps.core.services.door import acts
        try:
            # As the person asking: the saves' audit rows name them (door.acts).
            return acts(lambda actor: self._receive(request, item_id, d, Actor, receive_unit))(Actor.from_request(request))
        except Refused as refused:
            return api_response(success=False, status_code=refused.status, message=refused.message,
                                error=refused.as_error())

    def _receive(self, request, item_id, d, Actor, receive_unit):
        # One receive path (serial_receive.receive_unit, 2026-11-30): purchase_id / vendor_id name the
        # parents; po_id and po_line_id are gone with the old link keys.
        result = receive_unit(Actor.from_request(request), item_id, d.get('serial_number', ''),
                              purchase_id=d.get('purchase_id'), vendor_id=d.get('vendor_id'),
                              purchase_line_id=d.get('purchase_line_id'), cost=float(d.get('cost') or 0),
                              warranty_days=int(d.get('warranty_days', 0)),
                              warehouse_id=(d.get('site') or {}).get('warehouse_id') or d.get('warehouse_id'),
                              model_ida=d.get('model_number', ''))
        return api_response(data={'id': result['serial_id'], 'serial_ida': result['serial_ida'],
                                  'status': result['status']}, status_code=201, message='Serial received')


def _door(request, verb: str, serial_id: int, payload: dict):
    """Run serial~<verb> as the person asking; a refusal is the door's answer."""
    from apps.core.services.door import Actor, Refused
    from apps.core.services.verbs import run_command
    try:
        return run_command(Actor.from_request(request), verb, 'serial', serial_id, payload), None
    except Refused as refused:
        return None, api_response(success=False, status_code=refused.status, message=refused.message,
                                  error=refused.as_error())


class SerialIssueView(APIView):
    """serial~issue: a thin caller of the door command (services/serial/serial_commands.py)."""
    permission_classes = [IsOperations]

    @extend_schema(operation_id="products_serial_issue")
    def post(self, request, serial_id: int):
        d = request.data
        result, refused = _door(request, 'issue', serial_id, {k: d[k] for k in
                                ('customer_id', 'invoice_id', 'invoice_line_id', 'warranty_months') if k in d})
        return refused or api_response(data=result, message='Serial issued')


class SerialReturnView(APIView):
    """serial~return: a thin caller of the door command. The unit waits, returned, for inspection."""
    permission_classes = [IsOperations]

    @extend_schema(operation_id="products_serial_return")
    def post(self, request, serial_id: int):
        d = request.data
        result, refused = _door(request, 'return', serial_id,
                                {k: d[k] for k in ('reason', 'warehouse_id') if k in d})
        return refused or api_response(data=result, message='Serial returned; waiting for inspection')


class SerialReferenceView(APIView):
    """Attach a customer-owned serial to a document without formal receive."""
    permission_classes = [IsOperations]

    @extend_schema(operation_id="products_serial_reference")
    def post(self, request, item_id: int):
        get_object_or_404(Item, pk=item_id)
        d = request.data
        serial = svc.reference_existing(
            item_id=item_id,
            serial_number=d.get('serial_number', ''),
            customer_id=d.get('customer_id'),
            document_type=d.get('document_type', ''),
            document_id=d.get('document_id'),
            remaining_warranty_days=int(d.get('remaining_warranty_days', 0)),
        )
        return api_response(data={'id': serial.id, 'serial_ida': serial.serial_ida, 'status': serial.status},
                            status_code=201, message='Serial referenced')


class SerialHistoryView(APIView):
    """Full event history for a serial unit."""
    permission_classes = [IsOperations]

    @extend_schema(operation_id="products_serial_history")
    def get(self, request, serial_id: int):
        get_object_or_404(Serial, pk=serial_id)
        data = svc.get_history(serial_id)
        return api_response(data={'results': data, 'total': len(data)})


class SerialSearchView(APIView):
    """Search serials by serial number, customer, or vendor."""
    permission_classes = [IsOperations]

    @extend_schema(
        operation_id="products_serial_search",
        parameters=[
            OpenApiParameter(name='serial', description='Serial number search', required=False, type=str),
            OpenApiParameter(name='customer_id', description='Customer ID', required=False, type=int),
            OpenApiParameter(name='vendor_id', description='Vendor ID', required=False, type=int),
        ],
    )
    def get(self, request):
        serial_num = request.query_params.get('serial')
        customer_id = request.query_params.get('customer_id')
        vendor_id = request.query_params.get('vendor_id')

        if serial_num:
            results = svc.search_by_serial_number(serial_num)
        elif customer_id:
            results = svc.search_by_customer(int(customer_id))
        elif vendor_id:
            results = svc.search_by_vendor(int(vendor_id))
        else:
            return api_response(success=False, status_code=400, message='Provide serial, customer_id, or vendor_id')

        data = [{
            'id': s.id, 'serial_ida': s.serial_ida, 'item_ida': s.item_ida,
            'status': s.status, 'description': s.description,
            'warranty': s.warranty, 'refs': s.refs,
        } for s in results]
        return api_response(data={'results': data, 'total': len(data)})


class SerialWarrantyView(APIView):
    """Find serials with warranty expiring or expired."""
    permission_classes = [IsOperations]

    @extend_schema(
        operation_id="products_serial_warranty",
        parameters=[
            OpenApiParameter(name='days_ahead', description='Days ahead to check (default 30)', required=False, type=int),
            OpenApiParameter(name='expired', description='Show expired instead of expiring', required=False, type=bool),
        ],
    )
    def get(self, request):
        expired = request.query_params.get('expired', '').lower() == 'true'
        if expired:
            results = svc.warranty_expired()
        else:
            days = int(request.query_params.get('days_ahead', 30))
            results = svc.warranty_due(days)

        data = [{
            'id': s.id, 'serial_ida': s.serial_ida, 'item_ida': s.item_ida,
            'status': s.status, 'warranty': s.warranty,
        } for s in results]
        return api_response(data={'results': data, 'total': len(data)})


class SerialStatusChangeView(APIView):
    """Generic status change with audit logging."""
    permission_classes = [IsOperations]

    @extend_schema(operation_id="products_serial_status_change")
    def post(self, request, serial_id: int):
        get_object_or_404(Serial, pk=serial_id)
        d = request.data
        serial = svc.change_status(serial_id, d.get('status', ''), reason=d.get('reason', ''))
        return api_response(data={'id': serial.id, 'status': serial.status}, message='Status changed')
