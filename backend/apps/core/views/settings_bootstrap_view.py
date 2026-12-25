"""Settings bootstrap API — health check + import/fetch endpoints.

Three endpoints:
    GET  /wcapi/_settings_health/     — run health check, return report (public)
    POST /wcapi/_settings_bootstrap/  — import a settings bundle (an admin)
    POST /wcapi/_settings_fetch_hq/   — fetch from webclerk.com (requires Athena token, an admin)

The two writes sign in as every API route does, by the sign-in token (Bill, 2026-12-25, Q563:
no browser session). Until then they asked for a Django session and the is_staff flag.
"""
import logging

from django.http import JsonResponse
from django.views import View
from rest_framework.views import APIView

from apps.core.permissions import IsAdminRole

logger = logging.getLogger(__name__)


class SettingsHealthView(View):
    """GET /wcapi/settings-health/ — returns health check report.

    Public — read-only status check. The bootstrap screen needs this
    before the user can log in. Reports whether settings exist,
    not what they contain.
    """

    def get(self, request):
        from apps.core.services.setting_health import check_settings_health
        report = check_settings_health()
        return JsonResponse(report)


class SettingsBootstrapView(APIView):
    """POST /wcapi/settings-bootstrap/ — import a settings bundle.

    Body: JSON settings bundle (list of Setting records with UUIDs).
    Source: git pull → file upload → POST here.
    """
    permission_classes = [IsAdminRole]

    def post(self, request):
        body = request.data

        from apps.core.services import bundle_import
        result = bundle_import.run('settings', body, source='upload', load='settings')
        result['success'] = not result['errors']

        # Re-run health check after import
        from apps.core.services.setting_health import check_settings_health
        result['health'] = check_settings_health()

        status = 200 if result['success'] else 422
        return JsonResponse(result, status=status)


class SettingsFetchHqView(APIView):
    """POST /wcapi/settings-fetch-hq/ — fetch from webclerk.com.

    Body: {"athena_token": "..."}
    webclerk.com IS the path — hardcoded, not configurable.
    No token = 400.
    """
    permission_classes = [IsAdminRole]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        athena_token = str(body.get('athena_token') or '').strip()
        if not athena_token:
            return JsonResponse(
                {'success': False, 'error': 'Athena token required'},
                status=400,
            )

        from apps.core.services.setting_bootstrap import fetch_from_wchq
        result = fetch_from_wchq(athena_token)

        # Re-run health check after fetch
        from apps.core.services.setting_health import check_settings_health
        result['health'] = check_settings_health()

        status = 200 if result.get('success') else 422
        return JsonResponse(result, status=status)
