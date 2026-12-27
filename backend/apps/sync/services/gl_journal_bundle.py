"""
GL Journal Bundle — canonical format for all accounting handoffs.

WC3 produces the canonical bundle.json. Two destinations:
    1. Local file — downloaded by user, fed to the Journal Formatter tool
    2. Upstream HQ — Bundle record for multi-location consolidation

The Journal Formatter is a separate external-facing tool (like Statement
Sorter) that consumes bundle.json and produces output formatted for the
target accounting program (QuickBooks, Xero, Sage, etc.). WC3 does not
carry accounting program format specs — that's the formatter's job.

    Statement Sorter:   Bank CSV    → WC3 JSON     (inbound)
    Journal Formatter:  WC3 JSON    → Accounting    (outbound)

From the accountant's point of view, a standalone business and a
multi-location company produce identical bundle.json. Every entry
carries a source UUID from Setting(purpose='wc:company_profile').

Flow:
    GL Journals → build_gl_journal_bundle() → bundle.json
                                                  │
                                   ┌──────────────┼──────────────┐
                                   ↓                              ↓
                         Journal Formatter            send_upstream()
                         (external tool —             (Bundle record
                          QB / Xero / Sage)            at HQ)

Usage:
    from apps.sync.services.gl_journal_bundle import (
        build_gl_journal_bundle,
        send_gl_journal_bundle,
    )

    bundle = build_gl_journal_bundle(send_id)     # a send of a closed period (accounts.services.period_send)
    # Save as bundle.json for Journal Formatter or user download
    # OR send upstream for multi-location consolidation:
    send_gl_journal_bundle(connection, bundle)
"""
import logging
import time

logger = logging.getLogger(__name__)


def _get_company_source() -> dict:
    """Get the company source identifier from Setting(purpose='wc:company_profile').

    Returns {"uuid": str, "name": str, "ida": str} — the identity stamp
    on every journal entry. The accountant uses this to know which company
    produced the entry, whether standalone or multi-location.
    """
    try:
        from apps.core.models import Setting
        company = Setting.objects.filter(
            purpose='wc:company_profile', is_active=True,
        ).first()
        if company:
            config = company.config if isinstance(company.config, dict) else {}
            return {
                'uuid': str(company.uuid),
                'name': config.get('company', {}).get('name', ''),
                'ida': company.ida or '',
            }
    except Exception:
        pass
    return {'uuid': '', 'name': '', 'ida': ''}


def period_label(send: dict) -> str:
    """A send's period: 2026-11-09_2026-11-15, or start_2026-11-15 when it runs from the first entry."""
    return f"{send['start_date'] or 'start'}_{send['end_date']}"


def build_gl_journal_bundle(send_id: int) -> dict:
    """The GL journal bundle of one send (accounts/services/period_send.py): the entries of a closed
    period that went to accounting together. The same send always gives the same entries.

    The bundle is the canonical format — same structure whether it's downloaded for the Journal
    Formatter or sent upstream to HQ. ``date`` on an entry is the company's day of its dt_document,
    the day the books have it on; dt_created is only when the row was written.

    Returns a dict — save as bundle.json or pass to send_gl_journal_bundle().
    """
    from django.apps import apps as dj_apps

    from apps.accounts.services.period_send import SEND, entries_of
    from apps.transactions.services.time_sheet import company_day

    send = dj_apps.get_model('docs', 'Document').objects.get(pk=send_id, target_model=SEND).config
    journals = entries_of(send_id).values(
        'id', 'ida', 'account', 'debit', 'credit', 'type',
        'source_model', 'source_id', 'division', 'batch_id',
        'note', 'dt_created', 'dt_document', 'dt_journaled',
    )

    entries = []
    total_debits = 0.0
    total_credits = 0.0

    for j in journals:
        debit = float(j['debit'] or 0)
        credit = float(j['credit'] or 0)
        total_debits += debit
        total_credits += credit

        entries.append({
            'id': j['id'],
            'ida': j['ida'] or '',
            'account': j['account'] or '',
            'debit': debit,
            'credit': credit,
            'type': j['type'] or '',
            'source_model': j['source_model'] or '',
            'source_id': j['source_id'],
            'division': j['division'] or '',
            'batch_id': j['batch_id'],
            'note': j['note'] or '',
            'date': company_day(j['dt_document']).isoformat(),
            'dt_created': j['dt_created'],
            'dt_document': j['dt_document'],
            'dt_journaled': j['dt_journaled'],
        })

    return {
        'type': 'gl_journal',
        'version': '1.1',
        'source': _get_company_source(),
        'send': send_id,
        'period': period_label(send),
        'start_date': send['start_date'],
        'end_date': send['end_date'],
        'dt_built': int(time.time() * 1000),
        'entries': entries,
        'totals': {
            'entry_count': len(entries),
            'total_debits': round(total_debits, 2),
            'total_credits': round(total_credits, 2),
            'balanced': abs(total_debits - total_credits) < 0.01,
        },
    }


def send_gl_journal_bundle(connection, bundle_data: dict) -> dict:
    """Send a GL journal bundle to an upstream WC3 instance.

    The upstream does NOT load journals into its GL — it stores them
    as a Bundle for the Journal Formatter to consume. The accountant
    at HQ sees entries from each location tagged by company UUID.

    Args:
        connection: The Connection record for the upstream WC3
        bundle_data: The canonical bundle from build_gl_journal_bundle()

    Returns the upstream server's response.
    """
    import httpx
    import uuid
    from apps.sync.services.connections import outbound_key

    config = connection.config if isinstance(connection.config, dict) else {}
    endpoint = config.get('endpoint', '')
    key = outbound_key(connection)

    if not endpoint or not key:
        raise ValueError(
            f"Connection {connection.ida} missing endpoint or key in config"
        )

    url = endpoint.rstrip('/') + '/wcapi/sync/receive/'

    try:
        with httpx.Client(timeout=30) as client:
            resp = client.post(
                url,
                headers={'X-Sync-Key': key},
                json={
                    'idempotency_key': str(uuid.uuid4()),
                    'sequence': int(time.time()),
                    'payload': bundle_data,
                },
            )
            resp.raise_for_status()
            return resp.json()

    except httpx.ConnectError:
        raise ConnectionError(f"Cannot reach upstream at {endpoint}")
    except Exception as e:
        logger.exception("GL journal bundle send failed")
        raise ConnectionError(f"Bundle send error: {e}")
