"""Template fields API — discovers the fields a template may name.

Endpoint:
  GET /wcapi/_template_fields/  — discover available fields per model
"""
import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from apps.core.services.format_template import get_template_fields

logger = logging.getLogger(__name__)


class TemplateFieldsView(APIView):
    """Discover available template fields for a model.

    GET /wcapi/_template_fields/?model=order

    Returns fields, JSON subfields, related models, and example placeholders.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        model_name = request.query_params.get('model', '')
        if not model_name:
            return Response({
                'status': 'fail',
                'message': 'model query parameter is required (e.g. ?model=order)',
                'data': None,
            }, status=400)

        result = get_template_fields(model_name)
        if 'error' in result:
            return Response({
                'status': 'fail',
                'message': result['error'],
                'data': None,
            }, status=404)

        return Response({
            'status': 'success',
            'data': result,
        })
