"""Serial number API endpoints.

Reads. A serial changes through its commands (POST /wcapi/serial/<id>/issue/, /return/, /stock/)
or a save of the record; the route that set a status beside them is gone (R-007).
"""
from __future__ import annotations

from apps.core.permissions import IsOperations  # any login reached these (2026-11-29)
from rest_framework.views import APIView
from django.shortcuts import get_object_or_404
from apps.products.models.serial import Serial
from apps.products.models.item import Item
from apps.products.services.serial import serial_ops as svc
from common.api_responses import api_response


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
