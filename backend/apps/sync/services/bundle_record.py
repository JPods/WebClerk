"""What a sync route records of an exchange, written through the save door (R-012, Q541): the Bundle row
itself, and the entry a purchase keeps of the bundle it was sent in (refs.links.bundle[]).

The writer is the server: the route has checked the login's role, or the Connection's key, before it
calls. These records say what was sent and what came back; no role or Connection is given edit on them.
"""
from __future__ import annotations

import copy

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.sync.models.bundle import Bundle


def make(payload, **values) -> Bundle:
    """A new Bundle row holding ``payload`` on disk. ``connection`` is given as the row."""
    connection = values.pop('connection')
    made = save_record(Actor.system(source='sync'), {'connection_id': connection.pk, **values}, model_key='bundle')
    bundle = Bundle.objects.get(pk=made.obj_id)
    bundle.save_payload_to_disk(payload)
    return bundle


def note(bundle: Bundle, **values) -> None:
    """How the exchange went, on its Bundle; the caller's object is read again."""
    save_record(Actor.system(source='sync'), values, model_key='bundle', record_id=bundle.pk)
    bundle.refresh_from_db()


def add_to_purchase(purchase, entry: dict) -> None:
    """The purchase lists the bundle it was sent in."""
    refs = copy.deepcopy(purchase.refs) if isinstance(purchase.refs, dict) else {}
    refs.setdefault('links', {}).setdefault('bundle', []).append(entry)
    save_record(Actor.system(source='sync'), {'refs': refs}, model_key='purchase', record_id=purchase.pk)
    purchase.refresh_from_db()
