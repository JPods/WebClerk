"""Alice Sweep: copied values kept in step with their originals (Bill, 2026-11-28; links_sync.py).

A save puts the original on the stack (one open entry per record); the sweep, when load is low,
rewrites the copies and empties the stack without putting anything back; the audit finds what saves
never announce. Records flagged 'delete' reach the system administrator as one Action.
"""
import secrets

import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact, Pending
from apps.core.models.log import Log
from apps.core.models.pending import LINKS_REFRESH_PURPOSE
from apps.core.services import flagged_delete, links_sync, load
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import OrgBase
from apps.transactions.models import Order
from apps.transactions.models.project import Project

pytestmark = pytest.mark.django_db


def _stack():
    return Pending.objects.filter(purpose=LINKS_REFRESH_PURPOSE)


def _contact(**kw):
    return Contact.objects.create(email=f'{secrets.token_hex(3)}@example.com', **kw)


def _rename(contact, first, last='Lee', actor=None):
    contact.refresh_from_db()
    save_record(actor or Actor.system('test'), {'name_first': first, 'name_last': last},
                model_key='contact', record_id=contact.pk, expected_version=contact.version)
    contact.refresh_from_db()
    return contact


def _holders(contact, attention='Old Name', extra=None):
    element = {'id': contact.pk, 'attention': attention, 'purpose': 'owner', **(extra or {})}
    action = Action.objects.create(action={'en': 'call'}, refs={'links': {'contact': [dict(element)]}})
    project = Project.objects.create(name='Fit-out', refs={'links': {'contact': [{'id': contact.pk, 'attention': attention}]}})
    return action, project


def _copy(record, bucket='contact'):
    record.refresh_from_db()
    return record.refs['links'][bucket][0]


# ── the stack ─────────────────────────────────────────────────────────

def test_a_change_others_copy_puts_one_entry_on_the_stack_and_a_second_merges_into_it():
    ann = _contact(name_first='Ann', name_last='Lee')
    _rename(ann, 'Anne')
    assert _stack().count() == 1
    entry = _stack().get()
    assert (entry.model_name, entry.record_id) == ('contact', str(ann.pk))
    # attention is derived in Contact.save, after the door reads what changed: the entry names the
    # computed display_name; the sweep rewrites every declared field either way.
    assert 'display_name' in entry.changes['fields'] and entry.dt_processed == 0 and entry.attempts == 0

    ann.refresh_from_db()
    save_record(Actor.system('test'), {'title': 'Buyer'}, model_key='contact', record_id=ann.pk,
                expected_version=ann.version)
    assert _stack().count() == 1
    assert {'display_name', 'title'} <= set(_stack().get().changes['fields'])


def test_a_new_record_and_a_change_no_copy_shows_leave_the_stack_alone():
    bob = _contact(name_first='Bob')
    save_record(Actor.system('test'), {'email': 'bob-new@example.com', 'name_first': 'Bob'}, model_key='contact')
    assert _stack().count() == 0
    bob.refresh_from_db()
    save_record(Actor.system('test'), {'comments': {'process': []}}, model_key='contact', record_id=bob.pk,
                expected_version=bob.version)
    assert _stack().count() == 0


def test_the_entry_is_never_applied_at_save():
    ann = _contact(name_first='Ann', name_last='Lee')
    action, _project = _holders(ann)
    _rename(ann, 'Anne')
    assert _copy(action)['attention'] == 'Old Name'             # the sweep's work, not the save's


# ── the sweep ─────────────────────────────────────────────────────────

def test_the_sweep_rewrites_every_copy_empties_the_stack_and_puts_nothing_back():
    ann = _contact(name_first='Ann', name_last='Lee')
    action, project = _holders(ann, extra={'name': 'legacy value'})
    versions = (Action.objects.get(pk=action.pk).version, Project.objects.get(pk=project.pk).version)
    ann = _rename(ann, 'Anne')

    result = links_sync.sweep(force=True, why='test')
    assert result['done'] == 1 and result['failed'] == [] and result['queued'] == 0
    assert result['repaired'] == {'action.contact.attention': 1, 'project.contact.attention': 1}
    assert _copy(action)['attention'] == ann.attention == 'Anne Lee'
    assert _copy(project)['attention'] == 'Anne Lee'
    assert _copy(action)['purpose'] == 'owner' and _copy(action)['name'] == 'legacy value'   # not a copy: left
    assert (Action.objects.get(pk=action.pk).version, Project.objects.get(pk=project.pk).version) == \
        (versions[0] + 1, versions[1] + 1)
    assert _stack().count() == 0                                # its own writes queued nothing
    row = Log.objects.filter(purpose='alice', action='links_sweep').order_by('-id').first()
    assert row.config['details']['repaired_total'] == 2


def test_a_failing_entry_keeps_its_attempts_and_error_and_is_reported(monkeypatch):
    ann = _contact(name_first='Ann', name_last='Lee')
    _rename(ann, 'Anne')

    def broken(origin, pk):
        raise RuntimeError('holder table locked')
    monkeypatch.setattr(links_sync, 'refresh_copies', broken)
    result = links_sync.sweep(force=True)
    entry = _stack().get()
    assert entry.attempts == 1 and 'holder table locked' in entry.metadata['last_error']
    assert result['failed'][0]['record_id'] == str(ann.pk)

    Pending.objects.filter(pk=entry.pk).update(attempts=links_sync.MAX_ATTEMPTS)
    result = links_sync.sweep(force=True)
    assert result['taken'] == 0 and result['stuck'][0]['id'] == entry.pk     # no longer tried, still shown


def test_an_entry_whose_original_is_gone_leaves_the_stack():
    ann = _contact(name_first='Ann', name_last='Lee')
    _rename(ann, 'Anne')
    Pending.objects.filter(purpose=LINKS_REFRESH_PURPOSE).update(record_id='999999')
    assert links_sync.sweep(force=True)['original_gone'] == 1 and _stack().count() == 0


def test_the_sweep_waits_for_low_load_and_says_why_it_skipped(monkeypatch):
    ann = _contact(name_first='Ann', name_last='Lee')
    _rename(ann, 'Anne')
    monkeypatch.setattr(load, 'recent_requests', lambda **kw: 100)
    result = links_sync.sweep()
    assert result['skipped'].startswith('100 requests') and result['queued'] == 1
    row = Log.objects.filter(purpose='alice', action='links_sweep').order_by('-id').first()
    assert row.config['details']['skipped'] == result['skipped']

    monkeypatch.setattr(load, 'recent_requests', lambda **kw: None)
    assert 'not reachable' in links_sync.sweep()['skipped']

    monkeypatch.setattr(load, 'recent_requests', lambda **kw: 3)
    assert links_sync.sweep()['done'] == 1 and _stack().count() == 0


def test_the_request_counter_counts_per_minute(monkeypatch):
    class Fake:
        def __init__(self):
            self.data = {}

        def pipeline(self):
            return self

        def incr(self, key):
            self.data[key] = self.data.get(key, 0) + 1

        def expire(self, key, s):
            pass

        def execute(self):
            pass

        def mget(self, keys):
            return [self.data.get(k) for k in keys]
    fake = Fake()
    monkeypatch.setattr(load, '_redis', lambda: fake)
    now = 1_800_000_000.0
    for t in (now - 400, now - 120, now - 60, now):          # one is older than five minutes
        load.count_request(t)
    assert load.recent_requests(now=now) == 3
    assert load.is_low(now=now)[0] is True


# ── kept at save, as before ───────────────────────────────────────────

def test_a_phones_attention_still_follows_its_contact_at_save():
    from apps.communications.models import Phone
    ann = _contact(name_first='Ann', name_last='Lee')
    phone = Phone.objects.create(contact_id=ann.pk, number='+19185550100')
    ann = _rename(ann, 'Anne')
    phone.refresh_from_db()
    assert phone.attention == ann.attention


# ── the audit ─────────────────────────────────────────────────────────

def test_the_audit_reports_drift_legacy_keys_and_dead_copies_and_repairs_only_with_apply():
    ann = _contact(name_first='Ann', name_last='Lee')
    action, project = _holders(ann, attention='Somebody Else', extra={'name': 'legacy value'})
    org = OrgBase.objects.create(org_type='customer', company='Dead Co',
                                 refs={'links': {'contact': [{'id': ann.pk, 'display_name': 'stale'}]}})

    report = links_sync.audit(holder=None)
    assert report['drifted']['action.contact.attention'] == 1 and report['drifted']['project.contact.attention'] == 1
    assert report['legacy_keys']['action.contact.name'] == 1
    assert report['dead_copies']['orgbase.contact'] >= 1
    assert _copy(action)['attention'] == 'Somebody Else'                     # report only

    report = links_sync.audit(apply=True)
    assert report['repaired']['action.contact.attention'] == 1
    assert _copy(action)['attention'] == ann.attention and _copy(project)['attention'] == ann.attention
    # (a) normalized: a typed value the original has no home for is kept and reported, never dropped.
    assert _copy(action)['name'] == 'legacy value'
    assert report['legacy_kept_unrecoverable']['action.contact.name'] == 1
    # (d) the dead copy is cleared.
    assert 'contact' not in OrgBase.objects.get(pk=org.pk).refs['links']
    assert report['cleared']['orgbase.contact'] == 1

    # A writer outside the door (SQL) undoes it: the next audit names the field as drifting again.
    Project.objects.filter(pk=project.pk).update(refs={'links': {'contact': [{'id': ann.pk, 'attention': 'SQL'}]}})
    assert 'project.contact.attention' in links_sync.audit()['drifting_again']


# ── through the API, as a role ────────────────────────────────────────

def test_an_admins_edit_through_the_api_reaches_the_copies_after_the_sweep():
    admin = Contact.objects.create(email=f'adm-{secrets.token_hex(3)}@example.com', role='admin', name_first='Ada')
    ann = _contact(name_first='Ann', name_last='Lee')
    action, _project = _holders(ann)
    client = APIClient()
    client.force_authenticate(admin)
    ann.refresh_from_db()
    r = client.put(f'/wcapi/contact/{ann.pk}/', {'version': ann.version, 'name_first': 'Annie', 'name_last': 'Lee'},
                   format='json', HTTP_HOST='localhost')
    assert r.status_code == 200, r.content[:300]
    ann.refresh_from_db()
    assert ann.name_first == 'Annie' and _stack().count() == 1
    links_sync.sweep(force=True)
    assert _copy(action)['attention'] == ann.attention == 'Annie Lee' and _stack().count() == 0


# ── records flagged 'delete' ──────────────────────────────────────────

def test_flagged_records_make_one_action_updated_daily_and_closed_when_clean():
    Contact.objects.create(email=f'adm-{secrets.token_hex(3)}@example.com', role='admin', name_first='Ada')
    a, b = _contact(status='delete'), _contact(status='delete')
    order = Order.objects.create(status='delete')
    first = flagged_delete.tell_admin()
    action = Action.objects.get(pk=first)
    assert action.refs['alice']['counts'] == {'contact': 2, 'order': 1}
    assert '- contact: 2' in action.description['en'] and action.purpose == flagged_delete.PURPOSE

    Contact.objects.filter(pk=a.pk).update(status='active')
    assert flagged_delete.tell_admin() == first                              # updated, not another
    assert Action.objects.get(pk=first).refs['alice']['counts'] == {'contact': 1, 'order': 1}
    assert Action.objects.filter(purpose=flagged_delete.PURPOSE).count() == 1

    Contact.objects.filter(pk=b.pk).update(status='active')
    Order.objects.filter(pk=order.pk).update(status='open')
    assert flagged_delete.tell_admin() is None
    assert Action.objects.get(pk=first).status == 'complete'


# ── a copy of a copy (2026-11-29: the report said 3 where the repair found 4) ──

def test_a_stale_contact_cache_does_not_hide_an_action_copy_in_report_mode():
    from apps.communications.models import Phone
    ann = _contact(name_first='Ann', name_last='Lee')
    phone = Phone.objects.create(contact_id=ann.pk, number='+19185553234')
    stale = '918-555-3234'
    # The phone was normalized outside the door: the contact's own cache and an action's copy of the
    # contact both still hold the old number.
    Contact.objects.filter(pk=ann.pk).update(
        phone_id=phone.pk, refs={'links': {'phone': [{'id': phone.pk, 'number': stale, 'name': ''}]}})
    action = Action.objects.create(action={'en': 'call'},
                                   refs={'links': {'contact': [{'id': ann.pk, 'phone': stale}]}})
    assert Contact.objects.get(pk=ann.pk).phone == stale              # the property reads the cache

    report = links_sync.audit()
    assert report['drifted']['contact.phone.number'] == 1
    assert report['drifted']['action.contact.phone'] == 1            # seen without a repair first
    assert _copy(action)['phone'] == stale                            # report only

    assert links_sync.refresh_copies('contact', ann.pk)['action.contact.phone'] == 1
    assert _copy(action)['phone'] == '+19185553234'
    assert Contact.objects.get(pk=ann.pk).refs['links']['phone'][0]['number'] == stale   # its cache is the audit's



# ── Bill's rulings, 2026-11-29: (a) normalize, (d) clear dead copies, (e) clear stale names ──

def test_normalizing_drops_a_recoverable_legacy_key_and_fills_the_declared_shape():
    ann = _contact(name_first='Ann', name_last='Lee', title='Buyer')
    action = Action.objects.create(action={'en': 'call'}, refs={'links': {'contact': [
        {'id': ann.pk, 'attention': ann.attention, 'name_first': 'Ann', 'purpose': 'owner'}]}})
    assert links_sync.audit()['legacy_keys']['action.contact.name_first'] == 1
    report = links_sync.audit(apply=True)
    element = _copy(action)
    assert 'name_first' not in element and element['purpose'] == 'owner'          # recoverable: dropped
    assert element['title'] == 'Buyer' and element['id'] == ann.pk                  # the declared shape
    assert report['legacy_dropped']['action.contact.name_first'] == 1 and report['normalized']['action.contact'] == 1
    assert links_sync.audit()['totals']['legacy_keys'] == 0


def test_stale_names_in_buckets_that_declare_no_copy_are_cleared_keeping_the_id():
    org = OrgBase.objects.create(org_type='customer', company='Names Co', refs={'links': {
        'quote': [{'id': 81, 'name': 'zz-fake-quote'}], 'order': [{'id': 7, 'note': 'kept', 'channel': 'web'}]}})
    report = links_sync.audit()
    assert report['undeclared']['orgbase.quote.name'] == 1 and report['undeclared']['orgbase.order.channel'] == 1
    links_sync.audit(apply=True)
    links = OrgBase.objects.get(pk=org.pk).refs['links']
    assert links['quote'] == [{'id': 81}]
    assert links['order'] == [{'id': 7, 'note': 'kept', 'channel': 'web'}]          # not a ruled key: reported


def test_a_documents_org_snapshot_held_as_a_dict_is_kept_in_step():
    org = OrgBase.objects.create(org_type='customer', company='Old Co')
    order = Order.objects.create(status='open')
    Order.objects.filter(pk=order.pk).update(refs={'links': {'customer': {'id': org.pk, 'company': 'Old Co'}}})
    OrgBase.objects.filter(pk=org.pk).update(company='New Co')
    assert links_sync.audit()['drifted']['order.customer.company'] == 1
    assert links_sync.refresh_copies('orgbase', org.pk)['order.customer.company'] == 1
    assert Order.objects.get(pk=order.pk).refs['links']['customer'] == {'id': org.pk, 'company': 'New Co'}


def test_a_contacts_own_cache_is_the_one_link_shape():
    from apps.communications.models import Address
    ann = _contact(name_first='Ann', name_last='Lee')
    Address.objects.create(contact_id=ann.pk, address1='1 Main', address2='Suite 4', city='Tulsa',
                           address_type='billing')
    ann.refresh_from_db()
    ann.rebuild_communication_cache()
    entry = Contact.objects.get(pk=ann.pk).refs['links']['address'][0]
    assert entry['address_type'] == 'billing' and entry['address2'] == 'Suite 4' and 'name' not in entry


def test_a_short_value_that_only_matches_another_field_by_chance_is_kept():
    ann = _contact(name_first='Ann', name_last='Lee')
    action = Action.objects.create(action={'en': 'call'}, refs={'links': {'contact': [
        {'id': ann.pk, 'attention': ann.attention, 'tier': str(ann.version)}]}})   # '1' equals version by chance
    report = links_sync.audit(apply=True)
    assert _copy(action)['tier'] == str(ann.version)
    assert report['legacy_kept_unrecoverable']['action.contact.tier'] == 1


# ── links to records that no longer exist (Bill, 2026-11-29: "Remove") ──

def test_apply_removes_links_to_records_that_are_gone_and_logs_which_ids_went():
    ann = _contact(name_first='Ann', name_last='Lee')
    project = Project.objects.create(name='Fit-out', refs={'links': {'contact': [
        {'id': ann.pk, 'attention': ann.attention}, {'id': 987_654}, {'id': 987_655}]}})
    version = Project.objects.get(pk=project.pk).version
    report = links_sync.audit()
    assert report['original_missing']['project.contact'] == 2 and report['missing_policy'] == 'remove'
    assert len(Project.objects.get(pk=project.pk).refs['links']['contact']) == 3          # report only

    report = links_sync.audit(apply=True)
    assert report['removed']['project.contact'] == 2
    project.refresh_from_db()
    assert [e['id'] for e in project.refs['links']['contact']] == [ann.pk] and project.version == version + 1
    row = Log.objects.filter(purpose='audit', action='links_pruned', model_name='project').latest('id')
    assert row.config['changes']['refs.links.contact']['removed'] == {str(project.pk): [987_654, 987_655]}
    assert links_sync.audit()['totals']['original_missing'] == 0


def test_an_archived_or_inactive_record_is_not_gone():
    hidden = _contact(name_first='Hid', name_last='Den')
    Contact.objects.filter(pk=hidden.pk).update(is_active=False)
    project = Project.objects.create(name='Kept', refs={'links': {'contact': [{'id': hidden.pk}]}})
    report = links_sync.audit(apply=True)
    assert 'project.contact' not in report['original_missing']
    assert Project.objects.get(pk=project.pk).refs['links']['contact'] == [{'id': hidden.pk}]


def test_a_bucket_whose_model_cannot_be_resolved_and_an_id_that_is_not_a_number_are_never_pruned(monkeypatch):
    project = Project.objects.create(name='Odd', refs={'links': {'contact': [{'id': 'abc'}, {'id': 987_656}]}})
    report = links_sync.audit(apply=True)
    assert report['ids_not_numbers']['project.contact'] == 1
    assert [e['id'] for e in Project.objects.get(pk=project.pk).refs['links']['contact']] == ['abc']

    Project.objects.filter(pk=project.pk).update(refs={'links': {'contact': [{'id': 987_657}]}})
    real = links_sync.origin_model
    monkeypatch.setattr(links_sync, 'origin_model', lambda origin: None if origin == 'contact' else real(origin))
    report = links_sync.audit(apply=True)
    assert report['unresolved_buckets']['project.contact'] == 1 and 'project.contact' not in report['removed']
    assert Project.objects.get(pk=project.pk).refs['links']['contact'] == [{'id': 987_657}]


def test_deleting_a_record_takes_a_one_sided_link_to_it_off_the_records_that_name_it():
    from apps.docs.models import Tag
    admin = Contact.objects.create(email=f'adm-{secrets.token_hex(3)}@example.com', role='admin', name_first='Ada')
    tag = Tag.objects.create(name='pallet 7', security_level=1)
    # Written outside the door, as ai_audit writes an Audit's item link: the tag does not list it back.
    action = Action.objects.create(action={'en': 'count'}, refs={'links': {'tag': [{'id': tag.pk}]}})
    assert not (Tag.objects.get(pk=tag.pk).refs or {}).get('links', {}).get('action')
    client = APIClient()
    client.force_authenticate(admin)
    r = client.delete(f'/wcapi/tag/{tag.pk}/', HTTP_HOST='localhost')
    assert r.status_code in (200, 204), r.content[:300]
    assert Action.objects.get(pk=action.pk).refs['links']['tag'] == []
