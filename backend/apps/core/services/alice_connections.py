"""This installation's Connection to WC_HQ, read and never made here.

The Connection is a record: visible, edited by the owner, and switched off at any time. It is
seeded with the others (seed_connections). An import does not create one or switch one on; only
what an admin pulled from WC_HQ is recorded as having come over it (Bill, 2026-12-26, Q688).
"""
from __future__ import annotations

HQ_CONNECTION_IDA = 'wchq-conn-downstream'
HQ_DEFAULT_URL = 'https://www.webclerk.com'


def _hq_base_url() -> str:
    """WCHQ_URL from .env when set, else webclerk.com."""
    try:
        from apps.sync.services.connections import wchq_link
        base = wchq_link()[0]
        if base:
            return base.rstrip('/')
    except Exception:
        pass
    return HQ_DEFAULT_URL


def hq_connection():
    """The Connection what WC_HQ sends comes over, as it stands, or None when there is none."""
    from apps.sync.models.connection import Connection
    return Connection.objects.filter(ida=HQ_CONNECTION_IDA).first()
