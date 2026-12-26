"""
WebServing API views — the public catalogue.

    GET  /wcapi/webserving/search/     — search this company's published items, no login

Every view here answers strangers, so every view here is a ``PublicCatalogueView``: 404 unless the
company turned the public catalogue on (company_profile.public_catalogue_on).

register/, heartbeat/ and stats/ were removed 2026-11-29 (security audit M1; Bill: no
legacy): they imported a model that does not exist and answered every call with a 500.
Instance self-registration, if wanted again, needs a signed key, as a Connection has.
"""
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from common.api_responses import api_response
from apps.core.services.company_profile import public_catalogue_on

from .services import search_catalogue


class PublicCatalogueView(APIView):
    """No login needed, and no such address while the public catalogue is off."""
    permission_classes = [AllowAny]

    def initial(self, request, *args, **kwargs):
        if not public_catalogue_on():
            raise NotFound()
        super().initial(request, *args, **kwargs)


def _bad_request(message: str):
    return api_response(success=False, status_code=400, message=message,
                        error={'code': 'invalid_search', 'details': None})


class SearchView(PublicCatalogueView):
    """GET /wcapi/webserving/search/?q=<query>&lat=<lat>&lng=<lng>&radius=<miles>"""

    def get(self, request):
        query = request.query_params.get('q', '').strip()
        if not query:
            return _bad_request('Missing search query (q=)')
        try:
            lat = float(request.query_params.get('lat', ''))
            lng = float(request.query_params.get('lng', ''))
            radius = float(request.query_params.get('radius', '5'))
        except ValueError:
            return _bad_request('Missing or invalid location (lat=, lng=, radius=)')
        if not (-90 <= lat <= 90 and -180 <= lng <= 180 and radius > 0):     # NaN fails too
            return _bad_request('Missing or invalid location (lat=, lng=, radius=)')
        return api_response(data=search_catalogue(query, lat, lng, max(1.0, min(radius, 10.0))))
