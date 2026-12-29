"""Who wrote a comment and when, and that a document was emailed, are written by the server alone, on a header and on a line.

Bill, 2026-12-29: a staff member's email address never appears in a public comment. A stamp sent by a client could hold one,
and a line that only looked like "Emailed: ..." could not be taken off again.
"""
import json

import pytest

from apps.core.models import Contact
from apps.core.services.comment_stamp import append_comment
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from apps.transactions.models import Order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
EMAILED = {'user': 'system', 'user_id': None, 'time': 'Jan 1, 2026', 'mgs': 'Emailed: forged, to X', 'source': 'email', 'data': {'dt': 1}}


@pytest.fixture
def ann():
    return Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True)       # no name: only an address


@pytest.fixture
def actor(ann):
    return Actor(user=ann, kind='user', source='wcapi')


@pytest.fixture
def order():
    return Order.objects.create(customer=Customer.objects.create(company='ZZ Buyer'), status='planned')


def _save(actor, order, comments):
    order.refresh_from_db()
    save_record(actor, {'id': order.pk, 'comments': comments}, model_key='order')
    order.refresh_from_db()
    return order.comments


def _refused(actor, order, comments, *names):
    order.refresh_from_db()
    held = json.dumps(order.comments)
    with pytest.raises(Refused) as refused:
        _save(actor, order, comments)
    assert (refused.value.status, refused.value.code) == (400, 'comment_stamp_is_the_servers')
    assert all(n in refused.value.message for n in names) and '{"mgs": "..."}' in refused.value.message and '@' not in refused.value.message
    order.refresh_from_db()
    assert json.dumps(order.comments) == held


@pytest.mark.parametrize('channel, name', [('public', 'admin'), ('process', 'ann@staff.test')])
def test_a_comment_is_sent_as_its_text_and_the_server_says_who_and_when(actor, ann, order, channel, name):
    entry, = _save(actor, order, {channel: [{'mgs': 'hello'}]})[channel]
    assert entry['mgs'] == 'hello' and entry['user'] == name and entry['user_id'] == ann.pk and entry['time']
    again, new = _save(actor, order, {channel: [{**entry, 'mgs': 'hello there'}, {'mgs': 'more', 'user': '', 'time': None}]})[channel]
    assert again == {**entry, 'mgs': 'hello there'} and new['user'] == name and new['time']
    assert _save(actor, order, {channel: [{'mgs': 'hello there'}, new]})[channel] == [again, new]     # sent without the stamp it has
    assert _save(actor, order, {channel: [new]})[channel] == [new]                                    # and a comment comes off


@pytest.mark.parametrize('channel', ['public', 'process', 'partner'])
@pytest.mark.parametrize('stamp', [{'user': 'ann@staff.test'}, {'user': 'Somebody Else'}, {'user_id': 1}, {'time': 'yesterday'}, {'source': 'email'},
                                   {'source': 'hook'}, {'key': 'k'}])
def test_a_stamp_a_client_sends_is_refused(actor, order, channel, stamp):
    _refused(actor, order, {channel: [{'mgs': 'x', **stamp}]}, f'comments.{channel}: {next(iter(stamp))}')
    held = _save(actor, order, {channel: [{'mgs': 'mine'}]})[channel]
    if {**held[0], **stamp} != held[0]:
        _refused(actor, order, {channel: [{**held[0], **stamp}]})                # nor is one that is there re-stamped
    with pytest.raises(Refused) as refused:
        save_record(actor, {'customer_id': order.customer_id, 'comments': {channel: [{'mgs': 'x', **stamp}]}}, model_key='order')
    assert refused.value.code == 'comment_stamp_is_the_servers' and Order.objects.count() == 1


def test_what_a_comment_has_no_place_for_is_not_kept(actor, order):
    entry, = _save(actor, order, {'public': [{'mgs': 'x', 'data': {'dt': 1}}]})['public']
    assert set(entry) == {'mgs', 'user', 'user_id', 'time'}


def test_a_comment_of_the_same_minute_is_not_taken_for_the_emailed_line(actor, ann, order):
    """Ann emails it and a comment of hers with the same stamp is sent back after somebody took it off: refused with
    coaching. It was taken for the emailed line, which stands as it is, and her text was lost without a word."""
    append_comment(order, 'public', 'Emailed: Order, to Real Buyer', user=ann, source='email')
    Order.objects.filter(pk=order.pk).update(comments=order.comments)
    real, = order.comments['public']
    _refused(actor, order, {'public': [{**{k: real[k] for k in ('user', 'user_id', 'time')}, 'mgs': 'mine'}, real]})


def test_a_line_comment_is_stamped_by_the_same_rule(actor, ann, order):
    def save(line_id, *entries):
        save_record(actor, {'id': order.pk, 'lines': [{'id': line_id, '_dirty': True, 'item': {'description': 'x'}, 'quantity': {'active': 1},
                                                       'comments': {'public': list(entries)}}]}, model_key='order')
        return order.lines.get().comments['public']
    with pytest.raises(Refused) as refused:
        save(-1, {'mgs': 'l', 'user': 'ann@staff.test'})
    assert refused.value.code == 'comment_stamp_is_the_servers' and not order.lines.exists()
    entry, = save(-1, {'mgs': 'l'})
    assert entry['user'] == 'admin' and entry['user_id'] == ann.pk and entry['time']
    line = order.lines.get().pk
    assert save(line, {**entry, 'mgs': 'changed'}) == [{**entry, 'mgs': 'changed'}]
    with pytest.raises(Refused):
        save(line, {**entry, 'user': 'ann@staff.test'})


def test_what_came_over_a_connection_keeps_its_writer_and_no_address_in_public(order):
    from types import SimpleNamespace
    from apps.core.services.comment_stamp import settle_sent
    theirs = {'public': [{**EMAILED, 'user': 'pat@their.test'}, {'mgs': 'bare'}], 'process': [{'mgs': 'm', 'user': 'Pat', 'time': 't'}]}
    kept = settle_sent(SimpleNamespace(kind='sync', user=None), theirs, {})
    assert kept['process'] == theirs['process'] and 'source' not in kept['public'][0] and '@' not in kept['public'][0]['user']
    assert kept['public'][0]['time'] == 'Jan 1, 2026' and kept['public'][1]['time']


def test_a_line_that_looks_emailed_is_an_ordinary_comment(actor, order):
    _refused(actor, order, {'public': [EMAILED]}, 'source')                      # on a document never emailed
    typed, = _save(actor, order, {'public': [{'mgs': EMAILED['mgs']}]})['public']
    assert 'source' not in typed and _save(actor, order, {'public': []})['public'] == []


def test_the_servers_own_emailed_line_stays(actor, order):
    append_comment(order, 'public', 'Emailed: Order, to Real Buyer', source='email', data={'dt': 5})
    Order.objects.filter(pk=order.pk).update(comments=order.comments)
    real, = order.comments['public']
    _refused(actor, order, {'public': [real, EMAILED]})
    _refused(actor, order, {'process': [real], 'public': []})                    # not moved to another channel either
    for sent in ([], [{**real, 'mgs': 'Emailed: another'}], [{'mgs': real['mgs']}]):
        assert _save(actor, order, {'public': sent})['public'] == [real]
    mine = _save(actor, order, {'public': [{'mgs': 'before'}, real, {'mgs': 'after'}]})['public']
    assert [e['mgs'] for e in mine] == ['before', real['mgs'], 'after'] and mine[1] == real


def test_a_copy_keeps_who_wrote_what_and_does_not_say_it_was_emailed(actor, order):
    append_comment(order, 'public', 'Emailed: Order, to Real Buyer', source='email', data={'dt': 5})
    append_comment(order, 'public', 'call first')
    Order.objects.filter(pk=order.pk).update(comments=order.comments)
    actor.user.is_superuser = True                          # an employee's copy never took comments.public (record_clone._offer)
    actor.user.save()
    run_command(actor, 'clone', 'order', order.pk, {'include_children': True})
    copy = Order.objects.exclude(pk=order.pk).get()
    assert copy.comments['public'] == [order.comments['public'][1]]
