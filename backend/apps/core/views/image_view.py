"""
Image Library View — serves images through Alice's resolution pipeline.

GET /wcapi/_image/{model}/{ida}/tn.jpg
GET /wcapi/_image/{model}/{ida}/md.jpg
GET /wcapi/_image/{model}/{ida}/hires.jpg

Returns image bytes with cache headers. Falls through:
  local → remote library → placeholder (SVG).

Item images only, and it writes no record (security audit M5, 2026-11-29).
"""

from django.http import HttpResponse, HttpResponseNotFound
from django.utils.cache import patch_vary_headers
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.core.services.door import Actor

from apps.core.services.resolve_image import resolve_image, VALID_SIZES


def _not_found(reason: str) -> HttpResponseNotFound:
    """Plain text: the reason repeats parts of the address, and anyone may ask for one."""
    return HttpResponseNotFound(reason, content_type='text/plain; charset=utf-8')


class ImageView(APIView):
    """Serve images from the library pipeline."""

    # Anyone may ask; what they are shown is the picture of an item they may see, else the
    # placeholder (resolve_image.may_see). A signed-in person is known by their token, so the
    # app fetches its pictures itself; a bare <img> address is a visitor's (Q563, Q645).
    permission_classes = [AllowAny]

    def get(self, request, model_name: str, ida: str, size: str):
        # Strip file extension if present
        for ext in ('.jpg', '.jpeg', '.png'):
            size = size.replace(ext, '')

        if size not in VALID_SIZES:
            return _not_found(f"Unknown size '{size}'. Use: {', '.join(sorted(VALID_SIZES))}")

        result = resolve_image(Actor.from_request(request), model_name, ida, size)
        if result.get('error'):
            return _not_found(result['error'])

        if not result.get('bytes'):
            return _not_found('Image not found')

        response = HttpResponse(
            result['bytes'],
            content_type=result.get('content_type', 'image/png'),
        )

        # Cache headers — images don't change often. Private: what is shown depends on who asks,
        # so a shared cache must not hand one person's answer to another.
        if result['source'] == 'local':
            response['Cache-Control'] = 'private, max-age=86400'  # 24h
        elif result['source'] == 'placeholder':
            response['Cache-Control'] = 'private, max-age=3600'   # 1h (may get a real image soon)
        else:
            response['Cache-Control'] = 'private, max-age=43200'  # 12h
        patch_vary_headers(response, ['Authorization'])

        response['X-Image-Source'] = result.get('source', 'unknown')
        return response
