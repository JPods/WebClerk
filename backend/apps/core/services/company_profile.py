"""The company profile — the one ``wc:company_profile`` Setting — read a section at a time.

Cached, because operational saves read it (Item.save reads the cost basis; an order's birth
reads ``default``), and an operational save must not pay a query for admin configuration.
The cache is cleared when the profile is saved (signals/access_signals.py).

Sections a save reads: ``inventory`` (cost basis), ``pricing`` (minimum margin), ``defaults``
(Bill, 2026-11-05: ``defaults.terms`` is the company's terms when a customer has none;
``defaults.order_new.days`` and ``.priority`` are what a new order is born with — in config,
not metadata: defaults are company policy, metadata is the record's bookkeeping).
"""
from __future__ import annotations

COMPANY_CACHE = 'company_profile'


def company_config(section: str) -> dict:
    """One section of the company profile's ``config``; ``{}`` when the profile or the
    section is missing or is not an object."""
    from apps.core.models import Setting
    from apps.core.services.cache import cache_service
    key = cache_service.make_key(COMPANY_CACHE, section)
    cached = cache_service.get(key)
    if cached is not None:
        return cached
    company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    out = company.config.get(section, {}) if company and isinstance(company.config, dict) else {}
    out = out if isinstance(out, dict) else {}
    cache_service.set(key, out, ttl=0)
    return out


def public_catalogue_on() -> bool:
    """The public catalogue is switched on: ``config.webserving.public_search`` is true (Bill,
    2026-12-25, Q645: it ships off; missing, or anything but true, is off). One switch for
    everything a visitor with no login is shown of the items: the search (apps/webserving), the
    read of items (GET /wcapi/item/) and an item's picture (/wcapi/_image/).

    Read from the database each time, not through ``company_config``: that is cached per
    process, and a door turned off must be shut in every worker at once."""
    from apps.core.models import Setting
    company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).only('config').first()
    config = company.config if company and isinstance(company.config, dict) else {}
    section = config.get('webserving')
    return isinstance(section, dict) and section.get('public_search') is True
