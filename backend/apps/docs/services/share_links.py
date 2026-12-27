"""A private link that lets one person without a login open one document (Bill, 2026-12-17).

    document~share    {for, why, ends?, max_openings?}   make a link. Its address is answered once.
    document~shares   {}                                 this document's links; writes nothing
    document~unshare  {link_id}                          cancel one, at once

Who: a person who can see the document and may edit it (verbs.run_command asks the door), never
an agent and never a Connection.

The address is /wcapi/_shared/#<token>. The token follows the '#', which a browser keeps to
itself: it is not in the request, so no server, proxy or access log on the way ever holds it. The
page sends it in the body of a POST when the person presses Open (views/share_view.py). It is 256
random bits; the table keeps only its sha256.

``ends`` is a calendar day; the link works to 23:59 of it in the company's time zone.
"""
from __future__ import annotations

import hashlib
import secrets
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

from django.db.models import F, Q

PATH = '/wcapi/_shared/'
DEFAULT_DAYS = 14
MAX_DAYS = 90
MAX_OPENINGS = 1000
SHARE_LOG = 'document-share'


def _now_ms() -> int:
    return int(time.time() * 1000)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ── opening (views/share_view.py) ─────────────────────────────────────

def find(token: str):
    """The link a token opens, whatever its state; None when there is no such link."""
    from apps.docs.models import ShareLink
    if not token or len(token) > 200:
        return None
    return ShareLink.objects.select_related('document').filter(token_hash=token_hash(token)).first()


def maker_is_active(link) -> bool:
    """Whether the person who made the link is still an active contact. Making them inactive, or
    deleting them, stops their links (the lead, 2026-12-18, Q321); making them active again
    starts the ones still in date."""
    from apps.core.models import Contact
    return Contact.objects.filter(pk=link.made_by, is_active=True).exists()


def state(link) -> str:
    """The link's own state (ShareLink.state), or maker_inactive for a good link whose maker has left."""
    own = link.state(_now_ms())
    return 'maker_inactive' if own == 'active' and not maker_is_active(link) else own


def count_opening(link) -> bool:
    """Count one opening, if the link is still good at this instant. One conditional update: two
    people cannot both take the last opening, and a cancel made a moment ago is honoured."""
    now = _now_ms()
    return bool(type(link).objects
                .filter(Q(max_openings__isnull=True) | Q(openings__lt=F('max_openings')),
                        pk=link.pk, dt_cancelled=0, dt_expires__gt=now)
                .update(openings=F('openings') + 1, dt_last_opened=now))


# ── the commands ──────────────────────────────────────────────────────

def is_agent(user) -> bool:
    """An agent's login: its contact is an agent, or its address is one of this installation's
    agents, whatever role or flag it carries."""
    from django.conf import settings
    agents = {(getattr(settings, k, '') or '').strip().lower()
              for k in ('ALICE_WC_EMAIL', 'ANDI_WC_EMAIL', 'ATHENA_WC_EMAIL')} - {''}
    return getattr(user, 'role', '') == 'agent' or (getattr(user, 'email', '') or '').strip().lower() in agents


def _person(ctx):
    """The signed-in person. An agent's login is refused, whatever else it may do."""
    from apps.core.services.door import Refused
    user = getattr(ctx.actor, 'user', None)
    if user is None or is_agent(user):
        raise Refused(403, 'person_required', 'A private link is made and cancelled by a person, not by an agent.')
    return user


def _zone():
    from apps.transactions.services.time_sheet import company_zone
    return company_zone()


def _today() -> date:
    return datetime.now(_zone()).date()


def _day_end(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 23, 59, tzinfo=_zone()).timestamp() * 1000)


def _ends(value) -> int:
    from apps.core.services.door import Refused
    today = _today()
    last = today + timedelta(days=MAX_DAYS)
    if value in (None, ''):
        return _day_end(today + timedelta(days=DEFAULT_DAYS))
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        raise Refused(400, 'ends_not_a_date', 'ends is the last day the link works, as YYYY-MM-DD.', {'ends': str(value)[:40]})
    if not today <= day <= last or _day_end(day) <= _now_ms():
        raise Refused(400, 'ends_out_of_range',
                      f'A link ends between today and {MAX_DAYS} days from now ({last.isoformat()}).',
                      {'first': today.isoformat(), 'last': last.isoformat()})
    return _day_end(day)


def _openings(value) -> Optional[int]:
    from apps.core.services.door import Refused
    if value in (None, ''):
        return None
    number = int(value) if str(value).strip().isdecimal() else 0
    if not 1 <= number <= MAX_OPENINGS:
        raise Refused(400, 'max_openings_range',
                      f'The number of openings is a whole number from 1 to {MAX_OPENINGS}, or empty for no limit.')
    return number


def _text(data: dict, key: str, limit: int, ask: str) -> str:
    from apps.core.services.door import Refused
    text = ' '.join(str(data.get(key) or '').split())
    if not text:
        raise Refused(400, f'{key}_required', ask)
    if len(text) > limit:
        raise Refused(400, f'{key}_too_long', f'"{key}" is at most {limit} characters.', {'max': limit})
    return text


def _row(link, names: dict) -> Dict[str, Any]:
    """A link as its maker reads it: never the token, never its hash."""
    return {'id': link.pk, 'for': link.made_for, 'why': link.reason, 'state': state(link),
            'made_by': names.get(link.made_by) or f'contact {link.made_by}',
            'dt_created': link.dt_created, 'dt_expires': link.dt_expires,
            'openings': link.openings, 'max_openings': link.max_openings,
            'dt_last_opened': link.dt_last_opened, 'dt_cancelled': link.dt_cancelled}


def _log(ctx, action: str, link) -> None:
    from apps.core.models.log import Log
    Log.write(SHARE_LOG, action, user=ctx.actor.user, model_name='document', record_id=link.document_id,
              name=(ctx.obj.name or '')[:200],
              details={'link': link.pk, 'for': link.made_for, 'why': link.reason,
                       'dt_expires': link.dt_expires, 'max_openings': link.max_openings})


def share(ctx) -> Dict[str, Any]:
    """Make a private link to this document. The address is in this answer and nowhere else."""
    from django.conf import settings
    from urllib.parse import urlsplit
    from apps.core.services.door import Refused
    from apps.docs.models import ShareLink
    from apps.docs.services.document_sanitizer import held_message
    user, doc, data = _person(ctx), ctx.obj, ctx.data or {}
    if not doc.downloadable:
        raise Refused(409, 'document_held', held_message(doc), {'review_state': doc.review_state})
    made_for = _text(data, 'for', 200, 'Say who the link is for: a name or an email.')
    reason = _text(data, 'why', 500, 'Say why the link is made.')
    expires, limit = _ends(data.get('ends')), _openings(data.get('max_openings'))
    token = secrets.token_urlsafe(32)
    link = ShareLink.objects.create(document=doc, token_hash=token_hash(token), made_for=made_for, reason=reason,
                                    made_by=user.pk, dt_created=_now_ms(), dt_expires=expires, max_openings=limit)
    _log(ctx, 'made', link)
    base = (settings.PORTAL_URL or '').rstrip('/')
    local = urlsplit(base).hostname in (None, 'localhost', '127.0.0.1')
    return {'link_id': link.pk, 'address': f'{base}{PATH}#{token}',
            'note': ('This address opens only on this computer. Set PORTAL_URL in .env to the address '
                     'people outside open.') if local else '',
            'process_note': f'Private link {link.pk} made for {made_for}: {reason}'}


def shares(ctx) -> Dict[str, Any]:
    """This document's links, newest first, and the days a new one may end."""
    from apps.core.models import Contact
    from apps.docs.services.document_sanitizer import held_message
    _person(ctx)
    links = list(ctx.obj.share_links.order_by('-pk'))
    names = {c.pk: ' '.join(x for x in (c.name_first, c.name_last) if x) or c.email
             for c in Contact.objects.filter(pk__in={link.made_by for link in links})}
    today = _today()
    return {'links': [_row(link, names) for link in links],
            'held': '' if ctx.obj.downloadable else held_message(ctx.obj),
            'ends': {'first': today.isoformat(), 'default': (today + timedelta(days=DEFAULT_DAYS)).isoformat(),
                     'last': (today + timedelta(days=MAX_DAYS)).isoformat()}}


def unshare(ctx) -> Dict[str, Any]:
    """Cancel one of this document's links. It stops working now."""
    from apps.core.services.door import Refused
    user = _person(ctx)
    wanted = str((ctx.data or {}).get('link_id') or '')
    link = ctx.obj.share_links.filter(pk=int(wanted)).first() if wanted.isdecimal() else None
    if link is None:
        raise Refused(404, 'no_such_link', 'This document has no such link.')
    if link.dt_cancelled:
        return {'link_id': link.pk, 'already': True, 'process_note': f'Private link {link.pk} was already cancelled'}
    type(link).objects.filter(pk=link.pk).update(dt_cancelled=_now_ms(), cancelled_by=user.pk)
    _log(ctx, 'cancelled', link)
    return {'link_id': link.pk, 'process_note': f'Private link {link.pk} for {link.made_for} cancelled'}


def register() -> None:
    from apps.core.services.verbs import register_command
    from apps.core.services.verbs import Holds
    # A private link is the document's own, made and read by those who may change the document.
    link = Holds('document', says=('id', 'for', 'why', 'state', 'made_by', 'dt_created', 'dt_expires', 'openings',
                                   'max_openings', 'dt_last_opened', 'dt_cancelled'))
    register_command('document', 'share', share, says=('link_id', 'address', 'note'), posts=('docs.sharelink',))
    register_command('document', 'shares', shares, says=('held',),
                     holds={'links': link, 'ends': Holds('document', says=('first', 'default', 'last'))})
    register_command('document', 'unshare', unshare, says=('link_id', 'already'), posts=('docs.sharelink',))
