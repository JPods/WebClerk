"""
System Info View - which data set this server is on.

Anyone may ask that much: the sign-in page shows it, before there is a login. What software answers
here, whether DEBUG is on and how long the queue is are for the company's own staff (Bill, 2026-12-02:
say nothing about what software answered; S1-011).

For staff the pending queue is flagged when unprocessed pending records are older than 3 minutes
(sign of stuck/deadlocked processes).
"""
from django.conf import settings
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from decouple import config
import platform
import django

from apps.core.permissions import IsStaffRole
from apps.core.services import data_set
from common.models import json_limits

# 3 minutes in milliseconds — threshold for stale pending records
PENDING_STALE_MS = 3 * 60 * 1000


class SystemInfoView(APIView):
    """
    GET /wcapi/_system_info/

    anyone:     data_set {id, name, is_demo}
    signed in:  and what the app needs to work: instance_uuid, wchq, json_limits
    staff:      and server versions, DEBUG, the pending queue
    """
    permission_classes = [AllowAny]

    def get(self, request):
        # What the server and the database agree on (core/services/data_set.py)
        kind = data_set.data_set_kind()
        name = config('DATA_SET_NAME', default='Unknown Environment')
        told = {
            'data_set': {'id': kind, 'name': name, 'is_demo': kind == data_set.DEMO},
            'message': f'Connected to {name} ({kind})',
        }
        if request.user.is_authenticated:
            # The Athena token never leaves the server — the browser posts through /wcapi/_wchq_submit/.
            from apps.sync.services.connections import wchq_link
            told |= {
                'instance_uuid': config('WC_INSTANCE_UUID', default=''),
                'wchq': {'url': wchq_link()[0]},
                'json_limits': json_limits(),
            }
        if IsStaffRole().has_permission(request, self):
            told |= {
                'server': {
                    'debug': settings.DEBUG,
                    'django_version': django.VERSION[:3],
                    'python_version': platform.python_version(),
                },
                'pending': self._check_pending_health(),
            }
        return Response(told)

    @staticmethod
    def _check_pending_health():
        """Check for stale unprocessed pending records.

        Returns a dict with count, oldest_age_seconds, and a stale flag.
        Stale = count > 0 AND oldest record > 3 minutes old.
        """
        try:
            from apps.core.models.pending import Pending
            now_ms = int(timezone.now().timestamp() * 1000)
            cutoff_ms = now_ms - PENDING_STALE_MS

            unprocessed = Pending.objects.filter(dt_processed=0)
            count = unprocessed.count()

            if count == 0:
                return {'count': 0, 'stale': False, 'oldest_age_seconds': 0}

            oldest_dt = unprocessed.order_by('dt_created').values_list('dt_created', flat=True).first()
            oldest_age_seconds = round((now_ms - oldest_dt) / 1000) if oldest_dt else 0
            stale = oldest_dt < cutoff_ms if oldest_dt else False

            return {
                'count': count,
                'stale': stale,
                'oldest_age_seconds': oldest_age_seconds,
            }
        except Exception:
            return {'count': -1, 'stale': False, 'oldest_age_seconds': 0}
