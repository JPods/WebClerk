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
from rest_framework import serializers


class SerialListByItemView(APIView):
    """List all serials for an item, optionally filtered by status."""
    permission_classes = [IsOperations]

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


class SerialHistoryView(APIView):
    """Full event history for a serial unit."""
    permission_classes = [IsOperations]

    def get(self, request, serial_id: int):
        get_object_or_404(Serial, pk=serial_id)
        data = svc.get_history(serial_id)
        return api_response(data={'results': data, 'total': len(data)})


class SerialStatusChangeView(APIView):
    """Generic status change with audit logging."""
    permission_classes = [IsOperations]

    def post(self, request, serial_id: int):
        get_object_or_404(Serial, pk=serial_id)
        d = request.data
        serial = svc.change_status(serial_id, d.get('status', ''), reason=d.get('reason', ''))
        return api_response(data={'id': serial.id, 'status': serial.status}, message='Status changed')
