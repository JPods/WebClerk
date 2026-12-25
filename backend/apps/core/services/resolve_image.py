"""
Image Library Service — Alice's image resolution pipeline.

Three sources, checked in order:
  1. Local library (MEDIA_ROOT/images/{model}/{ida}/{size}.jpg)
  2. Remote library (Connection with purpose='image-library' → supplier/WC_HQ)
  3. Placeholder (generated SVG with initials)

Standard sizes:
  tn.jpg    — 90px max, thumbnail for lists/cards/badges
  md.jpg    — 256px, catalog grid/cards/profile
  hr.jpg    — original resolution, detail page/zoom/print

Standard format: .jpg (placeholders are SVG).
"""

import hashlib
import io
import logging
from pathlib import Path
from urllib.parse import quote

from django.conf import settings

logger = logging.getLogger('webclerk3.image_library')

# ── Standard sizes ──
SIZES = {
    'tn':    {'max_height': 90,  'max_width': 90},
    'md':    {'max_height': 256, 'max_width': 256},
    'hr': {'max_height': None, 'max_width': None},  # original
}

VALID_SIZES = set(SIZES.keys())


def get_image_root() -> Path:
    """Return the image library root directory."""
    root = Path(getattr(settings, 'MEDIA_ROOT', '')) / 'images'
    root.mkdir(parents=True, exist_ok=True)
    return root


#: The models whose images this anonymous route serves (security audit M5, 2026-11-29): the
#: frontend asks for item images only. Any other model is not found.
IMAGE_MODELS = ('item',)


def may_see(actor, model_name: str, ida: str) -> bool:
    """The asker may see this item: it is among the rows the read channel shows them. A visitor
    with no login sees a published item, and only while the public catalogue is switched on
    (Q645); a signed-in person sees what their role and scope show."""
    from apps.core.services.company_profile import public_catalogue_on
    from apps.core.services.record_serialize import visible_queryset
    if actor.kind == 'public' and not public_catalogue_on():
        return False
    _cls, rows = visible_queryset(model_name, actor=actor)
    return rows.filter(ida=ida).exists()


def resolve_image(actor, model_name: str, ida: str, size: str = 'tn') -> dict:
    """
    Resolve an image through the three-source pipeline: local file, remote library, placeholder.

    Writes no record (security audit M5, 2026-11-29). It used to write metadata.images on any
    model's record, found by ida, for an anonymous caller, outside the door. A remote image is
    still kept as a local file under the image root, so the library is asked once.

    A remote library is asked only for an item that exists, so the path parts are a real ida,
    not the caller's choice; an ida that names no item gets the same placeholder as an item with
    no image, so the route does not say which idas exist. An item the asker may not see
    (``may_see``) gets that placeholder too: its picture is not served, no library is asked.

    Returns {found: bool, path: str|None, bytes: bytes|None, source: str}
    """
    if size not in VALID_SIZES:
        return {'found': False, 'error': f"Invalid size '{size}'. Use: {', '.join(sorted(VALID_SIZES))}"}
    if model_name not in IMAGE_MODELS:
        return {'found': False, 'error': f"No images for '{model_name}'."}

    filename = f'{size}.jpg'

    if not may_see(actor, model_name, ida):
        return _generate_placeholder(model_name, ida, size)

    # 1. Local library
    local = _check_local(model_name, ida, filename)
    if local:
        return local

    # 2. Remote library (Connection-based); the item exists, since the asker may see it
    remote = _check_remote_library(model_name, ida, filename)
    if remote:
        _cache_locally(model_name, ida, filename, remote['bytes'])
        return remote

    # 3. Placeholder
    return _generate_placeholder(model_name, ida, size)


def _check_local(model_name: str, ida: str, filename: str) -> dict | None:
    """Check local image library."""
    root = Path(get_image_root()).resolve()
    # Try: images/{model}/{ida}/{size}.jpg — names come from an unauthenticated URL, so the
    # path must stay under the image root (Fable: '..' in model_name or ida reached out of it).
    path = (root / model_name / ida / filename).resolve()
    if root not in path.parents:
        return None
    if path.exists():
        return {
            'found': True,
            'path': str(path),
            'bytes': path.read_bytes(),
            'source': 'local',
            'content_type': 'image/jpeg',
        }
    return None


def _check_remote_library(model_name: str, ida: str, filename: str) -> dict | None:
    """Check remote image libraries via Connection records."""
    try:
        from apps.sync.models import Connection
    except ImportError:
        return None

    # Find connections with catalog library purpose
    connections = Connection.objects.filter(
        purpose__in=('catalog-library', 'image-library'),
        is_active=True,
    ).order_by('pk')

    for conn in connections:
        base_url = (conn.config or {}).get('base_url', '')
        if not base_url:
            continue

        url = f"{base_url.rstrip('/')}/{quote(model_name, safe='')}/{quote(ida, safe='')}/{filename}"
        try:
            import requests as req
            resp = req.get(url, timeout=5, allow_redirects=False)
            if resp.status_code == 200 and resp.headers.get('content-type', '').startswith('image/'):
                logger.info(f"Image found at remote library: {url}")
                return {
                    'found': True,
                    'bytes': resp.content,
                    'source': f'remote:{conn.name}',
                    'content_type': 'image/jpeg',
                }
        except Exception as e:
            logger.debug(f"Remote library {conn.name} failed for {url}: {e}")
            continue

    return None


def _cache_locally(model_name: str, ida: str, filename: str, image_bytes: bytes):
    """Cache a remotely-fetched image locally."""
    root = get_image_root()
    dir_path = root / model_name / ida
    dir_path.mkdir(parents=True, exist_ok=True)
    path = dir_path / filename
    path.write_bytes(image_bytes)
    logger.info(f"Cached image locally: {path}")


def _generate_placeholder(model_name: str, ida: str, size: str) -> dict:
    """Generate a simple SVG placeholder with initials."""
    dims = SIZES[size]
    h = dims['max_height'] or 200
    w = dims['max_width'] or 200
    side = min(w, h)

    # Extract initials from ida
    initials = ida[:2].upper() if ida else '??'

    # Color from ida hash
    hue = int(hashlib.md5(ida.encode()).hexdigest()[:2], 16) % 360
    bg = f'hsl({hue}, 25%, 85%)'
    fg = f'hsl({hue}, 30%, 35%)'

    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{side}" height="{side}" viewBox="0 0 {side} {side}">
  <rect width="{side}" height="{side}" rx="4" fill="{bg}"/>
  <text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle"
        font-family="Helvetica,Arial,sans-serif" font-size="{side * 0.35}" fill="{fg}">{initials}</text>
</svg>'''

    return {
        'found': False,
        'bytes': svg.encode('utf-8'),
        'source': 'placeholder',
        'content_type': 'image/svg+xml',
    }


def store_image(model_name: str, ida: str, size: str, image_bytes: bytes) -> dict:
    """Store an image in the local library."""
    if size not in VALID_SIZES:
        return {'error': f"Invalid size '{size}'. Use: {', '.join(sorted(VALID_SIZES))}"}

    filename = f'{size}.jpg'
    root = get_image_root()
    dir_path = root / model_name / ida
    dir_path.mkdir(parents=True, exist_ok=True)
    path = dir_path / filename
    path.write_bytes(image_bytes)

    return {
        'stored': True,
        'path': str(path),
        'size_bytes': len(image_bytes),
        'model_name': model_name,
        'ida': ida,
        'image_size': size,
    }


def list_images(model_name: str, ida: str) -> dict:
    """List all images for a record."""
    root = get_image_root()
    dir_path = root / model_name / ida
    images = {}
    for size_name in VALID_SIZES:
        path = dir_path / f'{size_name}.jpg'
        if path.exists():
            images[size_name] = {
                'exists': True,
                'size_bytes': path.stat().st_size,
                'path': str(path),
            }
        else:
            images[size_name] = {'exists': False}

    return {
        'model_name': model_name,
        'ida': ida,
        'images': images,
    }
