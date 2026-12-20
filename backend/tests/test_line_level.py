"""A new line takes its document's security_level (Bill, 2026-09-23: a new record starts where its
creator can see it).

Found 2026-12-19: the save door stamps the level on the document alone, so every line since
2026-09-21 kept the column default, 0 — unpublished, admin only. A salesperson could add a line
inside a work order and the line's own list never showed it to them. The line takes the level in
the one save every line goes through (BaseLineCore.save), so a conversion, a commitment and a
command give it too.

The second half holds the other side: the roles outside the company (customer, buyer, vendor,
manufacturer, rep) and agents see nothing through lists, exports or reports that they could not
see before, inside the document.
"""
import io
import json

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.constants.model_registry import get_model
from apps.core.models import Contact
from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.field_leaves import model_leaves
from apps.core.services.record_serialize import visible_queryset
from apps.core.services.save import save_record
from apps.orgs.models import OrgBase
from apps.products.models import Item

pytestmark = pytest.mark.django_db

DOCUMENTS = ['quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'requisition']


def _grant(model_key, role, block):
    from apps.core.models.setting import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    config = dict(setting.config or {})
    acc = dict(config.get('access') or {})
    acc['roles'] = {**(acc.get('roles') or {}), role: block}
    config['access'] = acc
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


def _fk(line_model):
    return next(f for f in ('quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'requisition')
                if any(x.name == f for x in line_model._meta.concrete_fields))


def _line(model_key, doc, **kw):
    cls = get_model(f'{model_key}_line')
    kw.setdefault('item', {'name': 'Widget'})
    kw.setdefault('quantity', {'active': 2})
    kw.setdefault('cost', {'unit': 41.37})
    return cls.objects.create(**{_fk(cls): doc}, **kw)


@pytest.fixture
def item():
    return Item.objects.create(name='Widget', sku='W-1', security_level=1)


# ── the level ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('level', [0, 1, 3])
@pytest.mark.parametrize('model_key', DOCUMENTS)
def test_a_new_line_takes_its_documents_level(model_key, level):
    doc = get_model(model_key).objects.create(security_level=level)
    line = _line(model_key, doc)
    line.refresh_from_db()
    assert line.security_level == level


def test_the_documents_level_wins_over_one_the_maker_names():
    doc = get_model('order').objects.create(security_level=2)
    assert _line('order', doc, security_level=0).security_level == 2


def test_a_line_added_through_the_door_takes_the_level(item):
    order = save_record(Actor.system(), {'model_name': 'order', 'lines': [
        {'item': {'item_id': item.pk}, 'quantity': {'active': 1}, '_dirty': True}]}).obj
    assert order.security_level == 1
    assert list(order.lines.values_list('security_level', flat=True)) == [1]


def test_saving_a_line_again_leaves_its_level_alone():
    """Set once. A level an admin gives one line is kept."""
    line = _line('order', get_model('order').objects.create(security_level=1))
    type(line).objects.filter(pk=line.pk).update(security_level=4)
    line = type(line).objects.get(pk=line.pk)
    line.quantity = {**line.quantity, 'active': 3}
    line.save()
    line.refresh_from_db()
    assert line.security_level == 4


def test_a_conversion_gives_its_lines_the_new_documents_level(item):
    from apps.transactions.models import Invoice, Order
    from apps.transactions.services.convert.convert import convert_order_to_invoice, convert_quote_to_order
    quote = get_model('quote').objects.create(security_level=1)
    _line('quote', quote, status='OPEN', item_fk=item, item={'id_num': item.pk}, price={'amount': 1})
    order = Order.objects.get(pk=convert_quote_to_order(quote.pk)['order_id'])
    assert list(order.lines.values_list('security_level', flat=True)) == [order.security_level] == [1]
    invoice = Invoice.objects.get(pk=convert_order_to_invoice(order.pk)['invoice_id'])
    assert list(invoice.lines.values_list('security_level', flat=True)) == [invoice.security_level] == [1]


def test_sales_sees_the_work_order_line_they_added(item):
    full = access.model_access('workorder')['admin']['view']
    line_full = access.model_access('workorder_line')['admin']['view']
    _grant('workorder', 'sales', {'view': full, 'edit': full, 'create': True, 'scope': {}})
    _grant('workorder_line', 'sales', {'view': line_full, 'edit': line_full, 'create': True, 'scope': {}})
    sales = Actor(user=Contact.objects.create(email='s@example.com', role='sales'))
    made = save_record(sales, {'model_name': 'workorder', 'lines': [
        {'item': {'item_id': item.pk}, 'line_type': 'build', 'quantity': {'active': 1}, '_dirty': True}]}).obj
    line = made.lines.get()
    assert visible_queryset('workorder_line', actor=sales)[1].filter(pk=line.pk).exists()


def test_a_change_to_the_documents_level_does_not_reach_its_lines():
    """What happens today, recorded and not decided: nothing carries a later change to the lines.
    Raising a document leaves its lines listed at the old level. Whether they follow is Bill's."""
    order = get_model('order').objects.create(security_level=1)
    line = _line('order', order)
    order.security_level = 5
    order.save()
    line.refresh_from_db()
    assert line.security_level == 1


# ── nobody outside sees more ────────────────────────────────────────────

OUTSIDE = ['customer', 'buyer', 'vendor', 'manufacturer', 'rep']


class _Html:
    """Stands in for the PDF writer: the report's HTML is the file, so a test can read it."""
    pages = [1]

    def __init__(self, string=None, **_kw):
        self.string = string

    def render(self):
        return self

    def write_pdf(self):
        return self.string.encode()


@pytest.fixture
def world(monkeypatch):
    """One document of each kind, all belonging to the same parties, with priced, costed lines.
    Each outside role gets the widest document block it could have — every line leaf but cost and
    price — and, as in the shipped access, no block on a line model."""
    orgs = {t: OrgBase.objects.create(company=t.title(), org_type=t, security_level=1)
            for t in ('customer', 'vendor', 'rep', 'manufacturer')}
    OrgBase.objects.filter(pk=orgs['customer'].pk).update(rep_id=orgs['rep'].pk)
    monkeypatch.setattr('weasyprint.HTML', _Html)
    docs = {}
    for key in DOCUMENTS:
        cls = get_model(key)
        names = {f.name for f in cls._meta.concrete_fields}
        own = {f: orgs[o].pk for f, o in (('customer', 'customer'), ('vendor', 'vendor')) if f in names}
        kw = {f'{f}_id': pk for f, pk in own.items()}
        if 'rep_id' in names:
            kw['rep_id'] = orgs['rep'].pk
        docs[key] = cls.objects.create(security_level=1, **kw)
        extra = {'price': {'unit': 77.77, 'amount': 77.77}} if key in ('quote', 'order', 'invoice') else {}
        _line(key, docs[key], **extra)
    money = ('cost', 'price', 'total', 'amount', 'margin', 'commission')
    plain = ('lines.item.', 'lines.quantity.', 'lines.id', 'lines.line_number', 'lines.status')

    def lines_seen(key):
        return ['id', 'ida', 'status'] + [p for p in access.model_access(key)['admin']['view']
                                          if p.startswith(plain) and p not in model_leaves(key)['opaque']
                                          and not any(w in p for w in money)]
    for key in ('quote', 'order', 'invoice'):
        for role in ('customer', 'buyer', 'rep'):
            scope = {'rep_id__in': '$user.org_ids.rep'} if role == 'rep' else {'customer_id__in': '$user.org_ids.customer'}
            _grant(key, role, {'view': lines_seen(key), 'edit': [], 'scope': scope})
    _grant('purchase', 'vendor', {'view': lines_seen('purchase'), 'edit': [], 'scope': {'vendor_id__in': '$user.org_ids.vendor'}})
    from apps.core.models import Report
    for key in DOCUMENTS + [f'{k}_line' for k in DOCUMENTS]:
        Report.objects.create(name=f'{key} print', ida=f'R-{key}', target_model=key, is_active=True,
                              output_type='print',
                              config={'template': 'order_confirmation'} if key == 'order' else {})
    people = {}
    for role in OUTSIDE + ['agent']:
        ids = {'customer': {'customer_id': orgs['customer'].pk}, 'buyer': {'customer_id': orgs['customer'].pk},
               'vendor': {'vendor_id': orgs['vendor'].pk}, 'rep': {'rep_id': orgs['rep'].pk}}.get(role, {})
        people[role] = Contact.objects.create(email=f'{role}@example.com', role=role, security_level=1, **ids)
    return {'docs': docs, 'people': people}


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _routes(docs):
    """Every way a line, its cost or its price could leave: lists, one record, printed and listed
    reports, the report's fields, a card's totals, the snapshot."""
    for key, doc in docs.items():
        line = doc.lines.get()
        for model, pk in ((key, doc.pk), (f'{key}_line', line.pk)):
            yield f'/wcapi/{model}/', {}
            yield f'/wcapi/{model}/{pk}/', {}
            yield f'/wcapi/{model}/', {'search': 'Widget'}
            yield f'/wcapi/{model}/id/1/999999999/', {}
            yield '/wcapi/report/run/', {'report': f'{model} print', 'model': model}
            yield '/wcapi/report/run/', {'report': f'{model} print', 'model': model, 'id': pk}
            yield '/wcapi/_report_fields/', {'model': model}
    yield '/wcapi/dashboard/', {}


def _seen(client, docs):
    return {f'{url} {json.dumps(params)}': (r.status_code, r.content)
            for url, params in _routes(docs) for r in [client.get(url, params)]}


def _levels(docs, level):
    for doc in docs.values():
        type(doc.lines.get()).objects.filter(pk=doc.lines.get().pk).update(security_level=level)


def _steady(answers):
    """Answers without what differs between two identical calls (the clock)."""
    import re
    return {k: (code, re.sub(rb'\d{1,2}:\d{2}(:\d{2})?|"(took|time|timestamp|duration|generated)[a-z_]*": ?[^,}]+', b'', body))
            for k, (code, body) in answers.items()}


@pytest.mark.parametrize('role', OUTSIDE)
def test_outside_roles_see_exactly_what_they_saw(world, role):
    client = _client(world['people'][role])
    _levels(world['docs'], 0)
    before = _steady(_seen(client, world['docs']))
    _levels(world['docs'], 1)
    after = _steady(_seen(client, world['docs']))
    assert [k for k in before if before[k] != after[k]] == []
    if role != 'manufacturer':      # the probe reaches lines: theirs, inside their document
        assert any(code == 200 and b'"line_number"' in body for code, body in after.values())
    for key, (_code, body) in after.items():
        assert b'41.37' not in body, f'cost in {key}'


@pytest.mark.parametrize('role', OUTSIDE)
@pytest.mark.parametrize('model_key', DOCUMENTS)
def test_outside_roles_list_no_line(world, role, model_key):
    from apps.core.services.door import Refused
    actor = Actor(user=world['people'][role])
    assert access.block_for(actor, f'{model_key}_line') is None
    try:
        assert not visible_queryset(f'{model_key}_line', actor=actor)[1].exists()
    except Refused as refused:
        assert refused.status in (403, 404)


def test_the_probe_finds_cost_and_price_where_a_role_may_read_them(world):
    bodies = b''.join(body for _code, body in _seen(_client(world['people']['agent']), world['docs']).values())
    assert b'41.37' in bodies and b'77.77' in bodies


def test_the_one_report_a_rep_prints_reads_the_same(world):
    order = world['docs']['order']
    r = _client(world['people']['rep']).get(
        '/wcapi/report/run/', {'report': 'order print', 'model': 'order', 'id': order.pk})
    assert r.status_code == 200 and b'Widget' in r.content and b'41.37' not in r.content


@pytest.mark.parametrize('model_key', DOCUMENTS)
def test_an_agent_lists_only_lines_it_can_read_inside_the_document(world, model_key):
    """An agent reads every line field inside a document already; the list now shows the same
    lines, and none of a document above its level."""
    agent = Actor(user=world['people']['agent'])
    inside = {p[6:] for p in access.model_access(model_key)['agent']['view'] if p.startswith('lines.')}
    assert set(access.model_access(f'{model_key}_line')['agent']['view']) <= inside
    hidden = get_model(model_key).objects.create(security_level=5)
    _line(model_key, hidden)
    documents = set(visible_queryset(model_key, actor=agent)[1].values_list('pk', flat=True))
    assert hidden.pk not in documents
    listed = {line.parent.pk for line in visible_queryset(f'{model_key}_line', actor=agent)[1]}
    assert listed and listed <= documents


# ── the one-time update ─────────────────────────────────────────────────

def _run(*args):
    out = io.StringIO()
    call_command('lines_take_document_level', *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def stale():
    """A line at 0 in a document at 1 (what the old save left), a line right already, and a line an
    admin raised above its document."""
    order = get_model('order').objects.create(security_level=1)
    low, right, raised = (_line('order', order) for _ in range(3))
    for line, level in ((low, 0), (raised, 4)):
        type(line).objects.filter(pk=line.pk).update(security_level=level)
    return order, low, right, raised


def _level(line):
    return type(line).objects.values_list('security_level', flat=True).get(pk=line.pk)


def test_the_update_lists_and_writes_nothing_by_default(stale):
    order, low, right, raised = stale
    out = _run()
    assert f'order {order.pk}' in out and f'line {low.pk}: 0 → 1' in out
    assert f'line {right.pk}:' not in out
    assert 'Dry run: 1 line' in out
    assert [_level(x) for x in (low, right, raised)] == [0, 1, 4]


def test_the_update_writes_the_level_alone_with_apply(stale):
    _order, low, right, raised = stale
    before = type(low).objects.filter(pk=low.pk).values().get()
    assert '1 line' in _run('--apply')
    after = type(low).objects.filter(pk=low.pk).values().get()
    assert {k for k in before if before[k] != after[k]} == {'security_level'}
    assert [_level(x) for x in (right, raised)] == [1, 4]
    assert 'Dry run: 0 lines' in _run()


def test_the_update_names_lines_left_at_0_by_a_document_at_0():
    """Such a document hides from everyone but an admin; the command says so and guesses nothing."""
    doc = get_model('workorder').objects.create(security_level=0)
    line = _line('workorder', doc)
    out = _run('--apply')
    assert f'workorder {doc.pk}' in out and 'document is at 0' in out
    assert _level(line) == 0
