"""Who may upload a document, to which record, and how much (Bill, 2026-11-29).

Bill: "Customers need to be able to upload documents of reasonable count and sizes. Example,
images of a broken serialized item."

- The parent: an upload that names a record must name one the uploader's door shows them
  (visible_queryset). Any login could attach to any record before.
- Portal people (customer, buyer, vendor, manufacturer) must name the record the upload is
  for, may send images and PDF only, and are held to the company's limits. Staff are not.
- The limits are company policy, in the company profile's config.portal_uploads, so a company
  changes them without code: max_mb, per_record, per_contact_per_day, types.
- A refusal coaches: the limit, and what to do instead.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

#: The shipped limits (the lead, 2026-11-29); company profile config.portal_uploads overrides.
DEFAULTS = {
    'max_mb': 10,
    'per_record': 10,
    'per_contact_per_day': 30,
    'types': ['image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/heic', 'application/pdf'],
}
DAY_MS = 24 * 60 * 60 * 1000


@dataclass
class Refusal:
    status: int
    code: str
    message: str


def limits() -> dict:
    from apps.core.services.company_profile import company_config
    return {**DEFAULTS, **company_config('portal_uploads')}


def is_portal(actor) -> bool:
    from apps.core.services.access import PORTAL_ROLES
    return actor.role in PORTAL_ROLES


def parent_refusal(actor, target_model: str, parent_id) -> Optional[Refusal]:
    """The parent must be a record this login's door shows them. No role uploads nothing."""
    if actor.is_guarded and actor.role is None:
        return Refusal(403, 'role_required', 'Your login has no role yet, so it cannot upload. '
                       'Ask an admin to give you one.')
    if not target_model and not parent_id:
        if is_portal(actor):
            return Refusal(400, 'parent_required',
                           'Say which record the upload is for: open the order, invoice or request '
                           'and upload from there.')
        return None
    from apps.core.services.record_serialize import visible_queryset
    try:
        _model, rows = visible_queryset(target_model, actor=actor)
        found = rows.filter(pk=int(parent_id)).exists()
    except (TypeError, ValueError):
        return Refusal(400, 'parent_invalid', f'"{target_model}" #{parent_id} is not a record.')
    if not found:
        return Refusal(404, 'parent_not_found', f'{target_model} #{parent_id} not found.')
    return None


def portal_refusal(actor, upload, mime_type: str, target_model: str, parent_id) -> Optional[Refusal]:
    """The company's limits on what a portal person uploads; None when it is within them."""
    if not is_portal(actor):
        return None
    from apps.docs.models import Document
    lim = limits()
    types = list(lim.get('types') or DEFAULTS['types'])
    if (mime_type or '').lower() not in types:
        return Refusal(415, 'upload_type',
                       f'Upload images (JPEG, PNG, GIF, WebP, HEIC) or PDF; "{mime_type}" is not one '
                       f'of them. Take a photo or save the file as PDF and upload that.')
    max_mb = float(lim.get('max_mb') or DEFAULTS['max_mb'])
    if upload.size > max_mb * 1024 * 1024:
        return Refusal(413, 'upload_too_large',
                       f'Files may be up to {max_mb:g} MB; this one is {upload.size / 1048576:.1f} MB. '
                       f'Send a smaller photo, or split the PDF.')
    per_record = int(lim.get('per_record') or DEFAULTS['per_record'])
    on_record = Document.objects.filter(target_model=target_model, record_id=int(parent_id),
                                        config__upload__portal=True).count()
    if on_record >= per_record:
        return Refusal(429, 'upload_record_full',
                       f'A record takes up to {per_record} files from the portal, and this one has '
                       f'{on_record}. Ask us to remove ones you no longer need, or add to a new request.')
    per_day = int(lim.get('per_contact_per_day') or DEFAULTS['per_contact_per_day'])
    since = int(time.time() * 1000) - DAY_MS
    today = Document.objects.filter(config__upload__contact_id=actor.user_id,
                                    config__upload__dt__gte=since).count()
    if today >= per_day:
        return Refusal(429, 'upload_daily_limit',
                       f'You may upload {per_day} files a day, and you have. Try again tomorrow, or '
                       f'write to us if this cannot wait.')
    return None


def stamp_upload(doc, actor) -> None:
    """Who uploaded it and when, on config.upload (the counts read it). A portal upload is
    published to its uploader (public, level 1) and carries their organization."""
    from apps.docs.services import document_owner
    config = dict(doc.config or {})
    config['upload'] = {'contact_id': actor.user_id, 'role': actor.role,
                        'portal': is_portal(actor), 'dt': int(time.time() * 1000)}
    doc.config = config
    if is_portal(actor):
        doc.confidential = document_owner.PUBLISHED
        doc.security_level = max(doc.security_level or 0, 1)
        org_ids = (actor.context() or {}).get('org_ids') or {}
        document_owner.stamp(doc, extra=org_ids.get('customer') or [])
    else:
        document_owner.stamp(doc)
