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


def _switched_on(section: str, name: str) -> bool:
    """``config.<section>.<name>`` is true; missing, or anything but true, is off. Read from the
    database each time, not through ``company_config``: that is cached per process, and what a
    company turns off must be off in every worker at once."""
    from apps.core.models import Setting
    company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).only('config').first()
    config = company.config if company and isinstance(company.config, dict) else {}
    block = config.get(section)
    return isinstance(block, dict) and block.get(name) is True


def agents_may_sign_off() -> bool:
    """An agent login may sign off (docs/services/checklists.py): ``config.sign_off.agents``. It ships
    off: "users sign off until the process is well understood by the users" (Bill, 2026-12-26)."""
    return _switched_on('sign_off', 'agents')


def checked_sign_off(block) -> None:
    """ValueError unless the company profile's ``config.sign_off`` is {agents: true or false}."""
    if not isinstance(block, dict) or not isinstance(block.get('agents', False), bool):
        raise ValueError('The company profile\'s config.sign_off is {"agents": true or false}.')


def keep_sign_off(obj, was: dict) -> None:
    """A Setting as a save is about to write it: whether agents sign is setting~agent_sign_off's to
    write, whoever saves and however the payload is shaped (the lead, 2026-12-27). A save that would
    change it is refused; one that leaves it out, or takes it away, keeps what is stored."""
    from apps.core.services.door import Refused
    if obj.purpose != 'wc:company_profile':
        return
    stored = was.get('config') if was.get('purpose') == obj.purpose else None
    before = stored.get('sign_off') if isinstance(stored, dict) else None
    config = obj.config if isinstance(obj.config, dict) else {}
    after = config.get('sign_off')
    if after == before:
        return
    wanted = after.get('agents') if isinstance(after, dict) else after
    if wanted is not None and wanted is not (isinstance(before, dict) and before.get('agents') is True):
        raise Refused(403, 'sign_off_by_command',
                      'Whether agents may sign off is not changed by a save. The owner or an admin changes it '
                      'with "Agents may sign off" on the Defaults page.', {'command': 'agent_sign_off'})
    config = {k: v for k, v in config.items() if k != 'sign_off'}
    obj.config = config if before is None else {**config, 'sign_off': before}


def any_staff_sets_commission() -> bool:
    """Any employee may set a document's commission from its customer's reps, not accounting and admins alone:
    ``config.commission.any_staff_may_populate`` (Bill, Q566). It ships off."""
    return _switched_on('commission', 'any_staff_may_populate')


def public_catalogue_on() -> bool:
    """The public catalogue is switched on: ``config.webserving.public_search`` is true (Bill,
    2026-12-25, Q645: it ships off; missing, or anything but true, is off). One switch for
    everything a visitor with no login is shown of the items: the search (apps/webserving), the
    read of items (GET /wcapi/item/) and an item's picture (/wcapi/_image/)."""
    return _switched_on('webserving', 'public_search')
