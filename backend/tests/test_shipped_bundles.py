"""The bundles WebClerk ships carry definitions that load: every wc:model definition in them is
for a model that exists, and its access validates as Setting.save would (2026-10-29: 67 of 70
shipped definitions had drifted — fields long gone, a 'manager' role, wildcards — and every
installation that loaded them was refused)."""
import importlib
import json
from pathlib import Path

import pytest

from apps.core.services import access

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json'])
def test_every_shipped_definition_validates(name):
    bundle = json.loads((BACKEND / name).read_text())
    problems = {s['parent_model']: p[:3] for s in bundle['settings'] if s.get('purpose') == 'wc:model'
                for p in [access.validate_access(s['parent_model'],
                                                 (s.get('config') or {}).get('access') or {})] if p}
    assert not problems, problems


#: Definitions the employee roles' rule (core 0080) says nothing about, with why it does not. A
#: model not here must have the rule's blocks: a new one is ruled on, or is named here.
NO_EMPLOYEE_RULE = {
    'ai_message': 'its own rows only (access.STAFF_MESSAGE_ACCESS)',
    'log': 'its own rows only (access.STAFF_LOG_ACCESS)',
    'campaign': 'sales edits, the others view (support/services/campaigns.access)',
    'setting': 'open read; a superuser edits',
    'package': 'its commands write it, nobody types one (access.package_blocks)',
    'alice_observation': 'Alice', 'alice_preset': 'Alice',
    'databrowser': 'a screen, not records', 'gantt': 'a screen, not records', 'wc': 'a screen, not records',
    'inventory_reservation': 'no such model any more (demo bundle)',
    'project_association': 'no such model any more (demo bundle)',
}
employee_rule = importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job')
#: time_sheet and time_entry: ruled after 0080, in transactions 0073 (the lead, 2026-12-22).
time_rule = importlib.import_module('apps.transactions.migrations.0073_time_roles_and_statuses')


def ruling(model):
    if model in time_rule.MODELS:
        return {r: time_rule.editor() for r in time_rule.EMPLOYEE_ROLES}
    if model == 'cash':                              # ruled again after 0080 (Q822, 2026-12-28)
        return access.cash_blocks()
    return employee_rule.employee_blocks(model)


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'])
def test_every_shipped_definition_has_the_employee_roles_as_ruled(name):
    """Bill, 2026-11-28: "We want people to be able to do their job"."""
    definitions = [s for s in json.loads((BACKEND / name).read_text())['settings'] if s.get('purpose') == 'wc:model']
    assert len(definitions) > 60
    wrong, unruled = {}, []
    for s in definitions:
        model, rule = s['parent_model'], ruling(s['parent_model'])
        if rule is None:
            unruled.append(model)
            continue
        roles = ((s.get('config') or {}).get('access') or {}).get('roles') or {}
        held = {r: roles[r] for r in employee_rule.EMPLOYEE_ROLES if r in roles}
        if held != rule:
            wrong[model] = sorted(held)
    assert not wrong
    assert set(unruled) <= set(NO_EMPLOYEE_RULE), 'rule on it in core 0080, or name it above'
