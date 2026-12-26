"""The nightly data cleanup proposes; a person confirms each row before anything is written.

Bill, 2026-12-25 (Q640): "Lets have a console display of questionable data and corrections. Users must
confirm each row before changes are made. Alice and wchq should read these changes to adapt our cleanup.
One line per data change with a link to open the record in another browser window."

A proposal is an alice_observation, category ``correction``: target_model and record_id name the Phone or
Address, config.cleanup says the field, what it held, what is proposed and the rule that proposed it.
status is proposed, then confirmed, refused or stale. The job (propose_all) makes the rows and marks stale
the ones whose record has since changed. It reads Phone and Address and writes neither.

    alice_observation~confirm   the proposed value is saved to the record through the door, as the person
                                confirming it: their role, the record's hooks and its history. A record that
                                no longer holds what the proposal saw is not written; the row becomes stale.
    alice_observation~refuse    nothing is written. The row stays, and that change is not proposed again.

Only these two commands, the job and its sweep write the four status values (behaviours.py holds a person's
save to that). The rules are the door's own: a number is what format_phone.repair_phone stores, so a
confirmed row is not proposed again. They are narrow on purpose (the review of 2026-12-25): no street
abbreviation, no city case, no number outside calling code 1, never ``full`` or ``country``.

What leaves the company (alice_export_learning) is the rule, the field, the decision and the values with
every letter an A and every digit a 9 (Q630: masked).
"""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Dict, List, Optional

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

CATEGORY = 'correction'
PROPOSED, CONFIRMED, REFUSED, STALE = 'proposed', 'confirmed', 'refused', 'stale'
STATUSES = (PROPOSED, CONFIRMED, REFUSED, STALE)
#: The job's switch and cap: Setting(purpose wc:feature, ida alice-data-cleanup), config {enabled, nightly_cap}.
SETTING_PURPOSE, SETTING_IDA = 'wc:feature', 'alice-data-cleanup'
#: Who decides, until a proposal's values are checked against the role's right to see the target field
#: (the review, section 3): the two roles that see every field of every record.
DECIDING_ROLES = ('superuser', 'admin')
#: Who is served a proposal at all (behaviours.AliceObservationBehaviour.rows_visible_to): the deciders, and
#: the agent login, which reads the decisions to adapt the rules. A proposal carries its record's
#: security_level, so the agent reads none for a record it may not see.
READING_ROLES = DECIDING_ROLES + ('agent',)
BATCH = 500

#: rule -> what it does, in words that carry no value from the record.
METHODS = {
    'repair_phone': 'written as +1 and ten digits',
    'repair_phone_default_us': 'written as +1 and ten digits; no country code was given, so +1 is assumed',
    'country_code_plus': 'country code written as +1',
    'us_state_code': 'US state written as its two letters',
    'us_zip': 'US zip written as 12345 or 12345-6789',
    'trim': 'spaces at the ends removed',
}
#: A North American number as the door stores it: area code and exchange each start 2 to 9, so a foreign
#: number with a trunk zero, or 000 000 0000, is never one.
_US_NUMBER = re.compile(r'\+1[2-9]\d{2}[2-9]\d{6}( x\d{1,6})?')
_ZIP_TYPED = re.compile(r'[0-9 -]+')
ADDRESS_FIELDS = ('address1', 'address2', 'city', 'state', 'zip')


# ── the rules ─────────────────────────────────────────────────────────

def phone_changes(phone) -> List[dict]:
    """What the door's own repair would store for this Phone, where the number is one of calling code 1."""
    from apps.core.services.format_phone import calling_code, repair_phone
    number, code = phone.number or '', phone.country_code or ''
    resolved = calling_code(code)
    if code.strip() and resolved != '1':
        return []                               # another country, or one the table cannot read
    repaired, repaired_code = repair_phone(number, code)
    if repaired != number:
        if not _US_NUMBER.fullmatch(repaired):
            return []
        named = resolved == '1' or number.strip().startswith('+')
        # Ten digits and no country: +1 is a guess, made only for a contact with an address in the US
        # (the owner has not ruled on the guess; the review of fix/w5, 3.3).
        if not named and not owner_has_us_address(phone.contact_id):
            return []
        return [{'field': 'number', 'was': number, 'proposed': repaired,
                 'method': 'repair_phone' if named else 'repair_phone_default_us',
                 'also': ['country_code'] if repaired_code != code else []}]
    if resolved == '1' and code != '+1':
        return [{'field': 'country_code', 'was': code, 'proposed': '+1', 'method': 'country_code_plus', 'also': []}]
    return []


def is_us_address(address) -> bool:
    """Country US; or no country, with a US state and a zip of five or nine digits."""
    from apps.core.services.format_address import US_STATES
    country = (address.country or '').strip().upper()
    if country:
        return country == 'US'
    state, digits = (address.state or '').strip(), re.sub(r'[ -]', '', (address.zip or '').strip())
    return ((state.lower() in US_STATES or state.upper() in US_STATES.values())
            and digits.isascii() and digits.isdigit() and len(digits) in (5, 9))


def owner_has_us_address(contact_id) -> bool:
    if not contact_id:
        return False
    from apps.communications.models.address import Address
    return any(is_us_address(a) for a in Address.objects.filter(contact_id=contact_id, is_active=True))


def address_changes(address) -> List[dict]:
    """Outer spaces, in any country; a US state as two letters and a US zip as 12345 or 12345-6789."""
    from apps.core.services.format_address import US_STATES
    us = (address.country or '').strip().upper() == 'US'
    out = []
    for field in ADDRESS_FIELDS:
        was = getattr(address, field) or ''
        proposed, method = was.strip(), 'trim'
        if us and field == 'state':
            code = US_STATES.get(proposed.lower()) or (
                proposed.upper() if len(proposed) == 2 and proposed.upper() in US_STATES.values() else None)
            if code and code != proposed:
                proposed, method = code, 'us_state_code'
        if us and field == 'zip' and _ZIP_TYPED.fullmatch(proposed):
            digits = re.sub(r'[ -]', '', proposed)
            written = {5: digits, 9: f'{digits[:5]}-{digits[5:]}'}.get(len(digits))
            if written and written != proposed:
                proposed, method = written, 'us_zip'
        if proposed != was:
            out.append({'field': field, 'was': was, 'proposed': proposed, 'method': method, 'also': []})
    return out


RULES = {'phone': phone_changes, 'address': address_changes}


# ── what a proposal holds ─────────────────────────────────────────────

def mask(value) -> str:
    """The value's shape with nothing of it: every letter an A, every digit a 9."""
    return ''.join('9' if c.isdigit() else 'A' if c.isalpha() else c for c in str(value if value is not None else ''))


def dedup_key(model_key: str, record_id, change: dict) -> str:
    """One per record, field, value seen and value proposed: a refusal blocks that change, not the field."""
    seen = hashlib.sha1(f"{change['was']}\x00{change['proposed']}".encode()).hexdigest()[:16]
    return f"cleanup:{model_key}:{record_id}:{change['field']}:{seen}"


def _row(model_key: str, record, change: dict) -> dict:
    also = f" Confirming also sets {', '.join(change['also'])}, as any save of the number does." if change['also'] else ''
    return {
        'category': CATEGORY, 'source': 'alice', 'status': PROPOSED,
        # As protected as the record it copies: whoever may not see the record does not see this.
        'security_level': record.security_level,
        'target_model': model_key, 'record_id': record.pk,
        'message': f"{model_key} {change['field']}: {METHODS[change['method']]}",
        'detail': f'Proposed by the nightly data cleanup. Nothing is changed until a person confirms it.{also}',
        'dedup_key': dedup_key(model_key, record.pk, change),
        'config': {'cleanup': {
            'record': f'{model_key} {record.pk}', 'field': change['field'], 'was': change['was'],
            'proposed': change['proposed'], 'method': change['method'],
            'masked': {'was': mask(change['was']), 'proposed': mask(change['proposed'])}}},
    }


def exported(config) -> dict:
    """An observation's config as it may leave the company: a proposal's values masked, the rest as it is."""
    config = dict(config) if isinstance(config, dict) else {}
    proposal = config.get('cleanup')
    if isinstance(proposal, dict):
        config['cleanup'] = {key: proposal[key] for key in ('field', 'method', 'masked') if key in proposal}
    return config


# ── the job ───────────────────────────────────────────────────────────

def job_setting() -> dict:
    """The job's config. No Setting is a broken installation, not a default."""
    from apps.core.models import Setting
    setting = Setting.objects.filter(purpose=SETTING_PURPOSE, ida=SETTING_IDA, is_active=True).first()
    if setting is None:
        raise LookupError(f'No Setting {SETTING_IDA} (purpose {SETTING_PURPOSE}): the data cleanup has no switch, '
                          'so it does not run. Migration core 0103 makes it.')
    config = setting.config if isinstance(setting.config, dict) else {}
    if not isinstance(config.get('enabled'), bool) or not isinstance(config.get('nightly_cap'), int):
        raise ValueError(f'Setting {SETTING_IDA}: config needs enabled (true or false) and nightly_cap (a number).')
    return config


def _proposals():
    from apps.ai_assistant.models.alice import AliceObservation
    return AliceObservation.objects.filter(category=CATEGORY)


def decisions() -> Dict[str, Dict[str, int]]:
    """{rule: {status: rows}}: what people did with each rule's proposals. Alice reads this to adapt."""
    out: Dict[str, Dict[str, int]] = {}
    for method, status in _proposals().values_list('config__cleanup__method', 'status'):
        counts = out.setdefault(method or '', {})
        counts[status or ''] = counts.get(status or '', 0) + 1
    return out


def sweep_stale() -> int:
    """Open proposals whose record is gone or no longer holds what the proposal saw become stale."""
    from apps.core.services.door import resolve_model
    stale = 0
    for pk in list(_proposals().filter(status=PROPOSED).values_list('pk', flat=True)):
        with transaction.atomic():
            # The proposal is locked and the record only read: a confirm locks proposal, then record.
            obs = _proposals().select_for_update().filter(pk=pk, status=PROPOSED).first()
            if obs is None:
                continue
            proposal = obs.config['cleanup']
            target = resolve_model(obs.target_model)[0].objects.filter(pk=obs.record_id).first()
            if _went_stale(obs, proposal, target):
                stale += 1
    return stale


def _went_stale(obs, proposal: dict, target) -> bool:
    if target is None:
        _decide(obs, STALE, None, 'The record no longer exists. Nothing was written.')
        return True
    found = getattr(target, proposal['field']) or ''
    if found != proposal['was']:
        _decide(obs, STALE, None, 'The record changed after this was proposed. Nothing was written.', found=found)
        return True
    return False


def propose_all() -> dict:
    """One run: sweep, read every active Phone and Address, propose. Writes one Log row. Changes no record."""
    from apps.core.models.log import Log
    config = job_setting()
    if not config['enabled']:
        counts: Dict[str, Any] = {'skipped': 'disabled'}
    else:
        counts = _propose(config['nightly_cap'])
        counts['decisions'] = decisions()
    Log.write('alice', 'data_cleanup', name='data_cleanup', details=counts)
    logger.info('Data cleanup: %s', counts)
    return counts


def _propose(cap: int) -> dict:
    from apps.core.services.door import Actor, resolve_model
    from apps.core.services.save import save_record
    counts: Dict[str, Any] = {'stale': sweep_stale(), 'read': {}, 'proposed': 0, 'open_already': 0,
                              'refused_before': 0, 'over_cap': 0, 'errors': 0}
    held = dict(_proposals().filter(status__in=(PROPOSED, REFUSED)).values_list('dedup_key', 'status'))
    actor = Actor.system('task')
    for model_key, rule in RULES.items():
        rows = resolve_model(model_key)[0].objects.filter(is_active=True).order_by('pk')
        counts['read'][model_key] = 0
        for record in rows.iterator(chunk_size=BATCH):
            counts['read'][model_key] += 1
            for change in rule(record):
                key = dedup_key(model_key, record.pk, change)
                if key in held:
                    counts['open_already' if held[key] == PROPOSED else 'refused_before'] += 1
                elif counts['proposed'] >= cap:
                    counts['over_cap'] += 1
                else:
                    try:
                        with transaction.atomic():
                            save_record(actor, _row(model_key, record, change), model_key='alice_observation')
                    except Exception as e:      # reported in the run's Log row; the rows after it still run
                        logger.exception('Data cleanup could not propose %s', key)
                        counts['errors'] += 1
                        # The type and the door's code only: a refusal's words can quote the value, and
                        # every staff role reads this Log row.
                        counts.setdefault('first_error', ' '.join(
                            x for x in (type(e).__name__, getattr(e, 'code', '')) if x))
                        continue
                    held[key] = PROPOSED
                    counts['proposed'] += 1
    return counts


# ── the two decisions ─────────────────────────────────────────────────

def _decide(obs, status: str, user, resolution: str, **facts) -> None:
    """Stamp the row. ``facts`` (found, applied) join config.cleanup."""
    config = dict(obs.config)
    config['cleanup'] = {**config['cleanup'], **facts}
    obs.config, obs.status, obs.resolved, obs.resolution = config, status, True, resolution
    fields = ['config', 'status', 'resolved', 'resolution']
    if user is not None:
        obs.acknowledged, obs.acknowledged_by, obs.dt_acknowledged = True, user, int(timezone.now().timestamp() * 1000)
        fields += ['acknowledged', 'acknowledged_by', 'dt_acknowledged']
    obs.save(update_fields=fields)


def _open_proposal(ctx):
    from apps.core.services.door import Refused
    obs, actor = ctx.obj, ctx.actor
    user = getattr(actor, 'user', None)
    if actor.kind != 'user' or user is None or actor.role not in DECIDING_ROLES:
        raise Refused(403, 'decided_by_an_administrator',
                      'A correction is confirmed or refused by a signed-in administrator. An agent proposes; '
                      'it does not decide.', {'roles': list(DECIDING_ROLES)})
    if obs.category != CATEGORY or not isinstance((obs.config or {}).get('cleanup'), dict):
        raise Refused(409, 'not_a_correction', 'This is not a proposed correction.', {'category': obs.category})
    if obs.status != PROPOSED:
        raise Refused(409, 'already_decided', f'This correction is already {obs.status}. A decision is not changed.',
                      {'status': obs.status})
    return obs, user


def _name(user) -> str:
    return (getattr(user, 'attention', '') or ' '.join(x for x in (user.name_first, user.name_last) if x)
            or f'contact {user.pk}')


def confirm(ctx) -> Dict[str, Any]:
    """Confirm a proposed correction: the proposed value is saved to the record, through the door, as you."""
    from apps.core.services.door import Refused, resolve_model
    from apps.core.services.save import save_record
    obs, user = _open_proposal(ctx)
    proposal = obs.config['cleanup']
    field, was = proposal['field'], proposal['was']
    # The proposal is locked (run_command); the record is locked second, as everywhere.
    target = resolve_model(obs.target_model)[0].objects.select_for_update().filter(pk=obs.record_id).first()
    if _went_stale(obs, proposal, target):
        # Told, not refused: a refusal would undo the stale mark.
        return {'id': obs.pk, 'status': STALE, 'messages': [obs.resolution],
                'process_note': f'alice_observation~confirm: stale, nothing written ({_name(user)})'}
    saved = save_record(ctx.actor, {field: proposal['proposed']}, model_key=obs.target_model, record_id=obs.record_id)
    applied = getattr(saved.obj, field) or ''
    if applied == was:
        # The door drops a field the role may not edit and saves the rest; here that is all of it.
        raise Refused(403, 'edit_not_permitted',
                      f'Your role may not change {field} on a {obs.target_model}, so nothing was confirmed.',
                      {'model_name': obs.target_model, 'field': field})
    _decide(obs, CONFIRMED, user, f'Confirmed by {_name(user)}. {obs.target_model} {field} was saved.', applied=applied)
    return {'id': obs.pk, 'status': CONFIRMED, 'messages': list(saved.messages),
            'process_note': f'alice_observation~confirm by {_name(user)}'}


def refuse(ctx) -> Dict[str, Any]:
    """Refuse a proposed correction: nothing is written, and that change is not proposed again."""
    obs, user = _open_proposal(ctx)
    _decide(obs, REFUSED, user, f'Refused by {_name(user)}. Nothing was written.')
    return {'id': obs.pk, 'status': REFUSED, 'messages': [],
            'process_note': f'alice_observation~refuse by {_name(user)}'}


def register() -> None:
    from apps.core.services.verbs import CONTACT_POSTS, register_command
    register_command('alice_observation', 'confirm', confirm, says=('messages',), posts=CONTACT_POSTS)
    register_command('alice_observation', 'refuse', refuse, says=('messages',))
