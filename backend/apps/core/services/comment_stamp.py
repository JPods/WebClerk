"""The stamp a comment carries — one shape for a person and for a hook.

CommentsPanel writes ``{user, mgs, time, user_id}`` into ``comments.<channel>``
(Bill, 2026-09-24: a comment a hook adds carries the same dt/user stamp as one
entered by hand).

``time`` is a displayed dt, not a functional one (Bill, 2026-09-24): local time with its
zone — "Sep 24, 2026, 05:05 PM EDT" — the exception to Axiom 14 recorded in
readmes/accepted-deviations.md. Nothing sorts or computes on it; order is list position.
A hook has no browser, so it uses the installation's zone (settings.TIME_ZONE).
"""
from __future__ import annotations

import re
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


#: The channel a customer reads, and that prints on a document. Who wrote there is never an email address.
PUBLIC = 'public'
_ADDRESS = re.compile(r'[^\s@<>()]+@[^\s@<>()]+')


def holds_address(text) -> bool:
    return bool(_ADDRESS.search(str(text or '')))


def without_addresses(text) -> str:
    """The text with each email address in it left out, and said to be."""
    return _ADDRESS.sub('(address)', str(text or ''))


def stamp(user=None, channel: str = '') -> dict:
    """Who and when, for a new comment in ``channel``. ``user`` is a Contact login or None (the system). A person with
    no name is their address where only the company reads; in public they are their role."""
    if user is not None and getattr(user, 'is_authenticated', False):
        name = ' '.join(filter(None, (getattr(user, 'name_first', ''), getattr(user, 'name_last', '')))).strip()
        if channel != PUBLIC:
            name = name or getattr(user, 'email', '') or f'contact {user.pk}'
        elif not name or holds_address(name):
            name = getattr(user, 'role', '') or 'staff'
        who = {'user': name, 'user_id': user.pk}
    else:
        who = {'user': 'system', 'user_id': None}
    return {**who, 'time': display_time()}


def display_time(now=None) -> str:
    """The panel's 'datetime_tz' label, in the installation's zone."""
    local = (now or timezone.now()).astimezone(ZoneInfo(settings.TIME_ZONE))
    return local.strftime('%b %-d, %Y, %I:%M %p %Z')


#: The ``source`` of the line that says a document was emailed (transactions/services/notify_email.py).
EMAIL = 'email'


def hold_emailed(obj, stored) -> int:
    """The lines that say an email was sent stay in ``obj.comments`` as they are stored, whatever a save sent; how many it
    lacked. Such a line is written without moving the version, so a form opened before it sends a list without it. A line
    the save did send, changed or not, is the stored one, in its place; one it lacks goes last."""
    lacked = 0
    for channel, entries in (stored if isinstance(stored, dict) else {}).items():
        kept = [e for e in entries if isinstance(e, dict) and e.get('source') == EMAIL] if isinstance(entries, list) else []
        if not kept:
            continue
        said = {(e.get('mgs'), e.get('time')) for e in kept}           # a role not shown the source sends it without
        comments = obj.comments if isinstance(obj.comments, dict) else {}
        sent = comments.get(channel) if isinstance(comments.get(channel), list) else []
        left, merged = list(kept), []
        for entry in sent:
            is_one = isinstance(entry, dict) and (entry.get('source') == EMAIL or (entry.get('mgs'), entry.get('time')) in said)
            if not is_one:
                merged.append(entry)
            elif left:
                merged.append(left.pop(0))
        lacked += len(left)
        obj.comments = {**comments, channel: merged + left}
    return lacked


def append_comment(record, channel: str, text: str, *, user=None, source: str | None = None,
                   key: str | None = None, data: dict | None = None) -> bool:
    """Append one stamped entry to ``record.comments[channel]`` — the one writer.

    The shape CommentsPanel reads: ``comments.<channel>`` is a list of
    ``{user, mgs, time, user_id}``, plus ``source`` (who wrote it: a hook, the cash door)
    and ``key`` when given, and ``data`` — the same fact for a program to read (amounts, a
    UTC ``dt`` in epoch ms; ``time`` is a label in the installation's zone). ``key`` makes the
    append idempotent: a retry that carries the
    same key writes nothing (an apply that runs twice records once). ``user`` is a Contact,
    a Contact id, or None for the system. Does not save; the caller saves ``comments``.
    Returns True when an entry was added.
    """
    if isinstance(user, int):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.filter(pk=user).first()
    comments = record.comments if isinstance(getattr(record, 'comments', None), dict) else {}
    entries = comments.get(channel)
    if not isinstance(entries, list):
        entries = []
    if key and any(isinstance(e, dict) and e.get('key') == key for e in entries):
        return False
    entry = {**stamp(user, channel), 'mgs': text}
    if source:
        entry['source'] = source
    if key:
        entry['key'] = key
    if data:
        entry['data'] = data
    entries.append(entry)
    comments[channel] = entries
    record.comments = comments
    return True
