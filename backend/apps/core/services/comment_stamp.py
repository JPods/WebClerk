"""The stamp a comment carries — one shape for a person and for a hook.

An entry of ``comments.<channel>`` is ``{user, mgs, time, user_id}`` (Bill, 2026-09-24: a comment a
hook adds carries the same dt/user stamp as one entered by hand). CommentsPanel sends the text; the
rest is written here, on a header and on a line, and no caller writes it (stamp_sent).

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
#: What the server alone writes on a comment: who, when, which of our code wrote it, and its facts for a program.
STAMP = ('user', 'user_id', 'time', 'source', 'key', 'data')


def _same_stamp(entry, held) -> bool:
    """What of the stamp the entry carries is what is stored: a role not shown a leaf sends the entry without it."""
    return all(held.get(k) == entry[k] for k in STAMP if k in entry)


def stamp_sent(sent, stored, user) -> tuple[dict, list]:
    """(the comments a caller sent, as they are to be stored; the stamps in them that nobody but the server may write).

    An entry that is one already stored in its channel keeps the stamp it has, and may have its text changed. Any other is
    new: it is its text, and gets the server's stamp, of ``user``. One that carries a stamp of its own is returned in the
    list, for the caller to refuse: who wrote a comment and when, and that a document was emailed, are the server's to
    say (Bill, 2026-12-29: a staff member's address never appears in a public comment)."""
    if not isinstance(sent, dict):
        return sent, []
    out, forged = dict(sent), []
    for channel, entries in sent.items():
        if not isinstance(entries, list):
            continue
        held = (stored if isinstance(stored, dict) else {}).get(channel)
        left = [e for e in held if isinstance(e, dict)] if isinstance(held, list) else []
        is_of: dict = {}
        for same in (lambda e, h: _same_stamp(e, h) and e.get('mgs') == h.get('mgs'),
                     # the line that says it was emailed is no other's, though one of the same person and minute looks alike
                     lambda e, h: _same_stamp(e, h) and any(e.get(k) not in (None, '') for k in STAMP)
                     and (h.get('source') != EMAIL or e.get('source') == EMAIL)):
            for n, entry in enumerate(entries):
                at = next((i for i, h in enumerate(left) if same(entry, h)), None) if isinstance(entry, dict) and n not in is_of else None
                if at is not None:
                    is_of[n] = {**left.pop(at), 'mgs': entry.get('mgs')}
        merged = []
        for n, entry in enumerate(entries):
            if n in is_of or not isinstance(entry, dict):
                merged.append(is_of.get(n, entry))
                continue
            its_own = [k for k in STAMP if entry.get(k) not in (None, '')]
            if its_own:
                forged.append(f'comments.{channel}: {", ".join(its_own)}')
            merged.append({**{k: v for k, v in entry.items() if k not in STAMP}, **stamp(user, channel)})
        out[channel] = merged
    return out, forged


def settle_sent(actor, sent, stored) -> dict:
    """stamp_sent for a save by ``actor``. A person's comment that brings its own stamp is refused. A row that came over a
    Connection keeps who wrote it and when, where it was written: but no line of it says that this WebClerk emailed
    anything, and none shows a person's address in public. Our own code's comments are the server's."""
    from apps.core.services.door import Refused
    if actor is None or actor.kind == 'system':
        return sent
    out, forged = stamp_sent(sent, stored, actor.user)
    if not forged:
        return out
    if actor.kind != 'sync':
        raise Refused(400, 'comment_stamp_is_the_servers',
                      f'Nothing was saved. {"; ".join(forged)}: who wrote a comment, when, and what it records are written by '
                      'WebClerk. Send a new comment as its text alone, {"mgs": "..."}. A comment already on the record goes back '
                      'as it was read, with its text changed if you like; if somebody changed it since, reload the record.',
                      {'stamps': forged})
    kept = [e for entries in (stored if isinstance(stored, dict) else {}).values() if isinstance(entries, list) for e in entries]

    def theirs(channel, entry):
        if not isinstance(entry, dict) or entry in kept:
            return entry
        entry = {k: v for k, v in entry.items() if not (k == 'source' and v == EMAIL)}
        if channel == PUBLIC and holds_address(entry.get('user')):
            entry['user'] = without_addresses(entry['user'])
        return entry if entry.get('time') else {**entry, **{k: v for k, v in stamp(None, channel).items() if not entry.get(k)}}
    return {channel: [theirs(channel, e) for e in entries] if isinstance(entries, list) else entries for channel, entries in sent.items()}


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
