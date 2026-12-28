"""Q806 (Bill, 2026-12-28): the company profile ships no key that nothing reads."""
import json

import pytest

from tests.shipped_reports import BACKEND

#: Read by nothing, so not shipped (Q806): the profile keys docs L3 found, and the mail server.
UNREAD = {'track_inventory', 'item_qty_precision', 'use_price_matrix', 'grace_period_1', 'grace_period_2',
          'grace_period_3', 'late_followup_days', 'export_format', 'default_division', 'fiscal_year_end_day',
          'fiscal_year_end_month', 'default_carrier', 'ship_condition', 'lead_response_days', 'recent_days',
          'smtp_host', 'smtp_port', 'smtp_user', 'smtp_password'}


def _keys(node):
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in _keys(v)}
    return {k for v in node for k in _keys(v)} if isinstance(node, list) else set()


@pytest.mark.parametrize('name', ['init-bundle.json', 'demo-bundle.json', 'settings-bundle.json',
                                  '../settings-bundle.json'])
def test_the_shipped_profile_holds_no_key_that_nothing_reads(name):
    profile, = (s for s in json.loads((BACKEND / name).read_text())['settings']
                if s['purpose'] == 'wc:company_profile')
    assert _keys([profile['config'], profile['prefs']]) & UNREAD == set()
