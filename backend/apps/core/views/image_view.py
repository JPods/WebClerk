"""
Image Library View — serves images through Alice's resolution pipeline.

GET /wcapi/image/{model}/{ida}/tn.jpg
GET /wcapi/image/{model}/{ida}/md.jpg
GET /wcapi/image/{model}/{ida}/hires.jpg

Returns image bytes with cache headers. Falls through:
  local → remote library → placeholder (SVG).

Item images only, and it writes no record (security audit M5, 2026-11-29).
"""

from django.http import HttpResponse, HttpResponseNotFound
from rest_framework.views import APIView

from apps.core.services.resolve_image import resolve_image, VALID_SIZES


def _not_found(reason: str) -> HttpResponseNotFound:
    """Plain text: the reason repeats parts of the address, and anyone may ask for one."""
    return HttpResponseNotFound(reason, content_type='text/plain; charset=utf-8')


class ImageView(APIView):
    """Serve images from the library pipeline."""

    # Allow unauthenticated access for images (public catalog use)
    authentication_classes = []
    permission_classes = []

    def get(self, request, model_name: str, ida: str, size: str):
        # Strip file extension if present
        for ext in ('.jpg', '.jpeg', '.png'):
            size = size.replace(ext, '')

        if size not in VALID_SIZES:
            return _not_found(f"Unknown size '{size}'. Use: {', '.join(sorted(VALID_SIZES))}")

        result = resolve_image(model_name, ida, size)
        if result.get('error'):
            return _not_found(result['error'])

        if not result.get('bytes'):
            return _not_found('Image not found')

        response = HttpResponse(
            result['bytes'],
            content_type=result.get('content_type', 'image/png'),
        )

        # Cache headers — images don't change often
        if result['source'] == 'local':
            response['Cache-Control'] = 'public, max-age=86400'  # 24h
        elif result['source'] == 'placeholder':
            response['Cache-Control'] = 'public, max-age=3600'   # 1h (may get a real image soon)
        else:
            response['Cache-Control'] = 'public, max-age=43200'  # 12h

        response['X-Image-Source'] = result.get('source', 'unknown')
        return response
