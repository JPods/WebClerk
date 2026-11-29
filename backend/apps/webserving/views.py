"""
WebServing API views — local inventory routing.

Public endpoint (no auth required — this is a search engine):
    GET  /wcapi/webserving/search/     — search local inventory

register/, heartbeat/ and stats/ were removed 2026-11-29 (security audit M1; Bill: no
legacy): they imported a model that does not exist and answered every call with a 500.
Instance self-registration, if wanted again, needs a signed key, as a Connection has.
"""
import logging

from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from common.api_responses import api_response
from .services import search_local_inventory

logger = logging.getLogger(__name__)


class SearchView(APIView):
    """Search local inventory across registered WebClerk instances.

    GET /wcapi/webserving/search/?q=<query>&lat=<lat>&lng=<lng>&radius=<miles>

    Public — no authentication required. This is a search engine.
    """
    permission_classes = [AllowAny]

    def get(self, request):
        query = request.GET.get('q', '').strip()
        if not query:
            return api_response(error='Missing search query (q=)', status=400)

        try:
            lat = float(request.GET.get('lat', ''))
            lng = float(request.GET.get('lng', ''))
        except (ValueError, TypeError):
            return api_response(
                error='Missing or invalid location (lat=, lng=)',
                status=400,
            )

        try:
            radius = float(request.GET.get('radius', '5'))
        except (ValueError, TypeError):
            radius = 5.0

        # Clamp radius to 1-10 miles
        radius = max(1.0, min(radius, 10.0))

        result = search_local_inventory(query, lat, lng, radius)
        return api_response(data=result)
