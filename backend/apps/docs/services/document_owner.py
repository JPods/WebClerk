"""Whose documents these are: the customer organization a document belongs to.

Bill, 2026-11-29: "We need customers to be able to view and download their own documents
published at their security_level." A document points at its parent by target_model and
record_id, and a role's scope cannot join across models. So a document carries its owner the
way actions and orders do: refs.links.customer, read by the portal scope
(access.PORTAL_CUSTOMER_ACCESS['document']). The parent decides it:

- the parent is a customer: that customer;
- the parent has customer_id (order, quote, invoice, cash, ...): that customer;
- the parent carries refs.links.customer (an action, a support request): those customers.

"Published" is the model's own two fields: confidential = 'public' and a security_level above 0
and within the reader's ceiling (the door's level gate). Blank is not published.
"""
from __future__ import annotations

import logging
from typing import Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

PUBLISHED = 'public'
BUCKET = 'customer'


def parent_of(target_model: Optional[str], record_id: Optional[int]):
    """The parent record, or None when it names no model or no row."""
    if not target_model or not record_id:
        return None
    from apps.core.constants.model_registry import get_model, normalize_table_key
    model = get_model(normalize_table_key(target_model) or target_model)
    if model is None:
        return None
    return model._base_manager.filter(pk=record_id).first()


def customer_ids_of(parent) -> Set[int]:
    """The customer organizations a parent record belongs to."""
    if parent is None:
        return set()
    ids: Set[int] = set()
    if parent._meta.model_name == 'customer':
        ids.add(parent.pk)
    customer_id = getattr(parent, 'customer_id', None)
    if isinstance(customer_id, int):
        ids.add(customer_id)
    refs = getattr(parent, 'refs', None)
    links = refs.get('links') if isinstance(refs, dict) else None
    for entry in (links or {}).get(BUCKET) or []:
        if isinstance(entry, dict) and isinstance(entry.get('id'), int):
            ids.add(entry['id'])
    return ids


def _entries(customer_ids: Iterable[int]) -> List[dict]:
    from apps.orgs.models import Customer
    from common.denorm_registry import link_entry
    return [link_entry(c, BUCKET) for c in Customer.objects.filter(pk__in=sorted(set(customer_ids)))]


def missing_customers(doc, extra: Iterable[int] = ()) -> Set[int]:
    """The customer ids this document should carry and does not yet."""
    wanted = customer_ids_of(parent_of(doc.target_model, doc.record_id)) | set(extra)
    refs = doc.refs if isinstance(doc.refs, dict) else {}
    have = {e.get('id') for e in ((refs.get('links') or {}).get(BUCKET) or []) if isinstance(e, dict)}
    return wanted - have


def stamp(doc, extra: Iterable[int] = ()) -> Set[int]:
    """Add the missing customer links to doc.refs (in memory; the caller saves). Returns them."""
    missing = missing_customers(doc, extra)
    if not missing:
        return set()
    refs = dict(doc.refs) if isinstance(doc.refs, dict) else {}
    links = dict(refs.get('links') or {})
    links[BUCKET] = list(links.get(BUCKET) or []) + _entries(missing)
    refs['links'] = links
    doc.refs = refs
    return missing
