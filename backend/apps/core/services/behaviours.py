"""What a particular model does on a verb — the code hooks, one class per model.

WC2's ``jAcceptButton`` had a ``Case of`` on the table: orders ran ``acceptOrders``,
invoices ``acceptInvoice``, items ``acceptItem``, and everything else fell to the default
``SAVE RECORD``. After the case, unconditionally, came the tail every table got —
keyTags, transaction validate, ``AcceptPostAction``, the sync record, the ``OnSave_<table>``
script — because there was nowhere else a record could be saved from.

This is that case list, dispatched instead of enumerated: a model's behaviour is looked
up by name, so adding a model does not mean editing the door, and the tail after it still
cannot be skipped. Bill, 2026-09-22: *"wc2 is much more crude than inheritance in wc3…
But the single flow creates a manageable path to maintain."* The flow is the door; the
inheritance is here.

Every verb has the same two moments (Bill, 2026-09-24, Channel_Inheritance.png):

    before_<verb>(ctx)   after the payload is authorized and assigned, before the base acts
    after_<verb>(ctx)    after the base succeeded and derived work is flushed

A method that is not defined does nothing: the default class is WC2's ``Else``. A hook
never has to be called — the verb calls it. A before hook may raise ``Refused`` to stop the
verb with a coached message and a code; an after hook may add a note to
``ctx.messages`` for the caller, and one that fails leaves the save standing (verbs.after).
What can be judged only on the record and lines as they are stored is ``judge_stored``: it is
asked last in a save, in its transaction, and a ``Refused`` there takes the whole save back. The user hooks (Report rules) run after the code hook at
each moment — see ``verbs.py``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import functools
from typing import Optional, Any, Dict, FrozenSet, List, Optional, Tuple



@dataclass
class HookContext:
    """What a hook is given. One object, so adding a fact later changes no signature."""
    actor: Any
    verb: str
    model_key: str
    obj: Any
    data: Dict[str, Any] = field(default_factory=dict)
    is_update: bool = False
    changed: FrozenSet[str] = frozenset()   # fields whose value this verb changed
    was: Dict[str, Any] = field(default_factory=dict)   # a save: each field's value before it
    linked: bool = False                    # a communication record linked back to its contact
    costs_are_servers: bool = False         # this save's costs are the server's own copy (a clone)
    servers: FrozenSet[str] = frozenset()   # the keys of data the server authored, not the caller (save's server_set)
    cost_watch: Any = None                  # cost_log.before's reading, for cost_log.after
    cost_by_hand: Any = None                # cost_by_hand.before's reading of an item's figures, for its after
    held_before: Dict[int, float] = field(default_factory=dict)   # a receipt's or an invoice's lines before this save (reversal.before)
    messages: List[str] = field(default_factory=list)

    @property
    def user(self):
        return self.actor.user

    @property
    def user_id(self):
        return self.actor.user_id


class ModelBehaviour:
    """The default: a record that needs nothing of its own. WC2's ``Else SAVE RECORD``."""

    #: The underscore signals this model's hooks read, wire name → type, beside the shared
    #: carrier signals (common/schemas/carrier.py). Declared here, so the door admits them
    #: and refuses any other (Bill, 2026-09-25).
    SIGNALS: Dict[str, type] = {}

    #: The fields a record cannot exist without, which only the caller knows (a BOM line's
    #: parent and child items, a line's document). `new` takes exactly these as values and
    #: refuses the rest; content a record needs is its Setting defaults or its ``is_new``
    #: case (Bill, 2026-09-26).
    NEW_REQUIRES: Tuple[str, ...] = ()

    #: Fields `new` also takes when sent, for a record that is complete at birth and never
    #: saved again (a Log row: append-only). Empty for every other model.
    NEW_ACCEPTS: Tuple[str, ...] = ()

    #: Fields that link to a parent by value, not by foreign key, that `new` may be born under:
    #: {field: parent model} (a serial's item_id: a serial outlives its item, 2026-11-30).
    VALUE_PARENTS: Dict[str, str] = {}

    #: The field a record made inside a parent fills, when it is not the field named for the
    #: parent's model: {parent model: field} (a BOM line made in an item: parent_item_id). `new`
    #: with ``_parent: {model, id}`` reads it (new._born_in, Bill 2026-12-08).
    PARENT_FIELDS: Dict[str, str] = {}

    #: The pair of fields that name a parent of any model, (model field, id field), for a record
    #: that belongs to whatever it was made in (a question's parent_model, parent_id). Read when
    #: the record has no field named for the parent; without it the two list each other in
    #: refs.links.
    GENERIC_PARENT: Optional[Tuple[str, str]] = None

    #: What this record must hold before anything is made inside it: when it has none of these
    #: assigned, `new` refuses every record made in it, with coaching (Bill, 2026-12-09: "In a
    #: new order, with no customer selected, I think the + add should be inactive until the
    #: customer is selected"). A document names customer and vendor; the one it has is the one
    #: that counts. What is made in it inherits that party and lists the document in refs.links.
    MADE_IN_NEEDS: Tuple[str, ...] = ()

    def rows_visible_to(self, actor, rows):
        """The model's own row gate, after level, role and scope (record_serialize.visible_queryset): rows
        of this model no field list can make safe for the reader are taken out here, so a list, a filter, a
        search, an ordering and a command all miss them alike. The default takes none out."""
        return rows

    def judge_stored(self, ctx: HookContext) -> None:
        """Raise Refused when what this save stored may not be; nothing of the save is kept. Writes nothing."""

    def hook(self, moment: str, ctx: HookContext) -> None:
        method = getattr(self, f'{moment}_{ctx.verb}', None)
        if callable(method):
            method(ctx)


_REGISTRY: Dict[str, ModelBehaviour] = {}
_DEFAULT = ModelBehaviour()


@functools.lru_cache(maxsize=None)
def _key(model_key: str) -> str:
    """One spelling per model: the door's (``to_model_name`` — ``billofmaterial`` for the
    route's ``bill_of_material``), so a behaviour registered by either name is found."""
    from apps.core.constants.model_registry import get_model, normalize_table_key, to_model_name
    model = get_model(normalize_table_key(model_key) or model_key)
    return (to_model_name(model) if model else None) or model_key


def register(model_key: str, behaviour: ModelBehaviour) -> None:
    _REGISTRY[_key(model_key)] = behaviour


def behaviour_for(model_key: str) -> ModelBehaviour:
    return _REGISTRY.get(_key(model_key), _DEFAULT)


def registered() -> Dict[str, str]:
    """What the door will branch to — the case list, readable at runtime."""
    return {key: type(b).__name__ for key, b in sorted(_REGISTRY.items())}


# ── the branches ──────────────────────────────────────────────────────

class SettingBehaviour(ModelBehaviour):
    """A Setting is authority, not business data: the door is what authorizes it."""

    def before_save(self, ctx: HookContext) -> None:
        # Setting.save() calls full_clean() and refuses an unauthorized write; reaching
        # here means the door has already applied the staff and superuser checks.
        ctx.obj._setting_create_authorized = True
        from apps.core.services import exercise
        config = ctx.obj.config if isinstance(ctx.obj.config, dict) else {}
        if ctx.obj.purpose == exercise.PURPOSE and config.get('kind') == exercise.KIND:
            exercise.check_script(config)

    def before_delete(self, ctx: HookContext) -> None:
        # Bill, 2026-10-28: Settings are the application's structure, protected from deletion
        # through the normal channel. Removing one is a deliberate act in a migration or a
        # command, where Setting.delete's own guard is lifted on purpose.
        from apps.core.services.door import Refused
        raise Refused(403, 'setting_protected',
                      'Settings define how the application is built, so they are not deleted '
                      'from the screen or the API. Change it instead, or ask an administrator '
                      'to retire it with a migration.',
                      {'id': getattr(ctx.obj, 'pk', None), 'purpose': getattr(ctx.obj, 'purpose', '')})


class LogBehaviour(ModelBehaviour):
    """A Log row is complete at birth (Bill, 2026-10-28: the browser writes through wcapi
    create): `new` takes its purpose and content, the responsible person is the acting user
    (Log.responsible), and it is never saved again, so it is not left marked is_new."""

    NEW_REQUIRES = ('purpose',)
    NEW_ACCEPTS = ('action', 'model_name', 'record_id', 'config', 'refs')

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.models.log import Log
        from apps.core.services.door import Refused
        try:
            Log.validate_entry(ctx.obj.purpose)
        except ValueError as e:
            raise Refused(400, 'log_refused', str(e), {'purpose': ctx.obj.purpose})
        from apps.core.services.access import LOG_STAFF_ROLES
        # Staff rows are their own: the responsible person is the one writing. Which purposes
        # they may write is their scope in the log Setting (the save refuses a row outside it).
        ctx.obj.user_id, ctx.obj.refs = Log.responsible(
            None if ctx.actor.role in LOG_STAFF_ROLES else ctx.obj.user_id, ctx.obj.refs)
        from apps.core.services.new import clear_mark
        clear_mark(ctx.obj)


class PendingBehaviour(ModelBehaviour):
    """A stock Pending is written by the stock services, which work past the door: the line, the
    count or the allocation makes it, and its apply marks it. A save that rewrote one would leave
    item.quantity and the layers disagreeing with the record that explains them, or apply it
    twice; a save that made one would move stock nothing accounts for. Pendings are permanent, so
    none is deleted here (Bill, 2026-12-17, Q306). Cash applications answer from their own guards,
    which name the way to undo one (transactions cash_door)."""

    #: What a stock Pending says and whether it has applied. Its name and comments may be edited.
    KEPT = frozenset({'purpose', 'model_name', 'record_id', 'changes', 'config', 'metadata', 'dt_processed'})

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.models.pending import DEFICIT_PURPOSE, INVENTORY_PURPOSES
        from apps.core.services.door import Refused
        stock = INVENTORY_PURPOSES + (DEFICIT_PURPOSE,)
        changed = sorted(self.KEPT & ctx.changed)
        if changed and (ctx.was.get('purpose') in stock or ctx.obj.purpose in stock):
            raise Refused(409, 'stock_pending_is_the_record',
                          f"Nothing was saved ({', '.join(changed)}): a stock Pending is the record of "
                          "a movement, written when the stock moves. To correct stock, change the "
                          "document line that moved it or save a count workorder (an inventory adjustment); "
                          "either writes a new Pending.", {'id': ctx.obj.pk, 'fields': changed})

    def before_delete(self, ctx: HookContext) -> None:
        from apps.core.models.pending import CASH_PURPOSES
        from apps.core.services.door import Refused
        if ctx.obj.purpose in CASH_PURPOSES:
            return
        raise Refused(409, 'pending_is_permanent',
                      "A Pending is permanent: it is the record of what changed, or of work still "
                      "to do. To undo a stock movement, change the document line that made it or "
                      "save a count workorder (an inventory adjustment).",
                      {'id': ctx.obj.pk, 'purpose': ctx.obj.purpose})


class ReportBehaviour(ModelBehaviour):
    """A report keeps config.log.count recent uses on metadata.used (services/report_use.py):
    a whole number 0..200, refused with coaching otherwise (Bill, 2026-11-29: "Perhaps we allow
    the users to set a report.config.log.count"). The stack itself no save changes
    (save.SERVER_KEPT_LEAVES). A rep is listed the reports a rep may print or send, and no
    other (report_access.rep_sees): the list and the run go by the one allowance."""

    def rows_visible_to(self, actor, rows):
        if actor.role != 'rep':
            return rows
        from apps.core.services.report_access import rep_sees
        return rows.filter(rep_sees())

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.services.door import Refused
        from apps.core.services.report_use import count_refusal
        config = ctx.obj.config if isinstance(ctx.obj.config, dict) else {}
        log = config.get('log')
        value = log.get('count') if isinstance(log, dict) else None
        refusal = count_refusal(value)
        if refusal:
            raise Refused(400, 'log_count', refusal, {'field': 'config.log.count', 'value': value})


BILL_MODELS = ('order',)


def _bill_to_document(obj) -> None:
    """An action bills to a document, named by its model and ida (action.config.billable).
    The customer, company and attention are the order's, copied here so the person can see
    they chose the right order. A line of the order is offered, not required: one gives the
    rate and the item ("We can offer but not force", 2026-12-16). With no order, billable is the
    person's choice, and the time may go straight on an invoice (Bill, 2026-12-19, Q395)."""
    bill = obj.config.get('billable') if isinstance(obj.config, dict) else None
    if not isinstance(bill, dict):
        return
    from apps.core.services.door import Refused
    ida = str(bill.get('ida') or '').strip()
    if not ida:
        bill.update(ida='', record_id=None, order_line=None)
        return
    model = str(bill.get('model_name') or 'order').strip().lower()
    if model not in BILL_MODELS:
        raise Refused(400, 'bill_model', f'Time is billed to an order; "{model}" is not one.',
                      {'field': 'config.billable.model_name', 'allowed': list(BILL_MODELS)})
    from apps.transactions.models import Order, OrderLine
    order = Order.objects.filter(ida__iexact=ida).first()
    if order is None:
        raise Refused(400, 'bill_order_not_found',
                      f'There is no order {ida}. Choose an open order, or clear the entry to track the time without billing it.',
                      {'field': 'config.billable.ida', 'ida': ida})
    if bill.get('record_id') != order.pk:
        bill['is_billable'] = True            # a newly chosen order makes the time billable
    company = order.company if isinstance(order.company, dict) else {}
    bill.update(model_name=model, ida=order.ida, record_id=order.pk,
                customer_id=order.customer_id, contact_id=order.contact_id,
                company=company.get('name') or '', attention=order.attention or '')
    line_id = bill.get('order_line')
    if not line_id:
        bill['order_line'] = None
        return
    line = OrderLine.objects.filter(pk=line_id, order_id=order.pk).first()
    if line is None:
        raise Refused(400, 'bill_line_not_on_order', f'Line {line_id} is not a line of order {order.ida}.',
                      {'field': 'config.billable.order_line', 'order_line': line_id, 'ida': order.ida})
    unit = (line.price or {}).get('unit')
    if unit is not None:
        bill['rate'] = float(unit)
    if line.item_fk_id:
        bill['product_set'] = [line.item_fk_id]


class ActionBehaviour(ModelBehaviour):
    """An action links to whoever filed it and to the documents named in its
    ``_attachments`` signal, schedules from its parents, and pushes its children when its
    own dates move. Its text is written as branch.leaf (``action.en``), never as an
    alternate name (Bill, 2026-09-24)."""

    SIGNALS = {'_attachments': list}          # document ids to link (KanbanBoardPage)

    def hook(self, moment: str, ctx: HookContext) -> None:
        """Before any verb on an action: the standing cost.log Action is kept from the logins
        it is about (cost_log.keep), one rule for save, delete and every command."""
        if moment == 'before':
            from apps.core.services import cost_log
            cost_log.keep(ctx)
        super().hook(moment, ctx)

    def before_save(self, ctx: HookContext) -> None:
        """An action's project is its project_id; project_name and project_ida are the project's,
        copied here so a list can show and group by them. Choosing a project fills both; a name
        typed or sent alone that is one project's name takes that project, and one that is no
        project's is kept as a bare name with no project (Bill, 2026-12-11: "project_name does
        not query to offer existing projects": the form now searches projects by project_id)."""
        obj = ctx.obj
        _bill_to_document(obj)
        # A deadline chosen while nothing is expected is also when it is expected (Bill,
        # 2026-12-11: "Choosing dt_deadline should also populate dt_expected if it is null").
        if 'dt_deadline' in ctx.changed and obj.dt_deadline and not obj.dt_expected:
            obj.dt_expected = obj.dt_deadline
        # Each contact an action is assigned to is one of its contacts (Bill, 2026-12-11:
        # "assiged_to should have the contact records related"): refs.links.contact gains them,
        # and the save writes the action onto each contact. Unassigning leaves the link; the
        # contact may belong to the action for another reason.
        if 'assigned_to' in ctx.changed and isinstance(obj.assigned_to, list):
            refs = obj.refs if isinstance(obj.refs, dict) else {}
            links = refs.setdefault('links', {})
            listed = links.get('contact') if isinstance(links.get('contact'), list) else []
            have = {(e.get('id') if isinstance(e, dict) else e) for e in listed}
            for entry in obj.assigned_to:
                contact_id = entry.get('id') if isinstance(entry, dict) else entry
                if isinstance(contact_id, int) and contact_id and contact_id not in have:
                    listed.append({'id': contact_id})
                    have.add(contact_id)
            links['contact'] = listed
            obj.refs = refs
        from apps.core.services.door import Refused
        pending = ctx.data.get('_attachments')
        if isinstance(pending, list) and not all(str(doc_id).isdigit() for doc_id in pending):
            raise Refused(400, 'attachment_not_an_id', 'Each attachment is the id of a document.', {'_attachments': pending})
        if not ({'project_id', 'project_name'} & set(ctx.changed)):
            return
        from apps.transactions.models import Project
        project = None
        if 'project_id' in ctx.changed:
            if obj.project_id:
                project = Project.objects.filter(pk=obj.project_id).first()
                if project is None:
                    raise Refused(400, 'project_not_found',
                                  f'There is no project {obj.project_id}; choose one from the search.',
                                  {'field': 'project_id', 'id': obj.project_id})
            elif 'project_name' not in ctx.changed:
                obj.project_name, obj.project_ida = '', ''
                return
        if project is None:
            name = (obj.project_name or '').strip()
            found = list(Project.objects.filter(name__iexact=name)[:2]) if name else []
            project = found[0] if len(found) == 1 else None
        if project is None:
            obj.project_id, obj.project_ida = 0, ''
            return
        obj.project_id = project.pk
        obj.project_name = project.name or project.ida or str(project.pk)
        obj.project_ida = project.ida or ''

    def after_save(self, ctx: HookContext) -> None:
        if 'config' in ctx.changed and ctx.is_update:
            from apps.core.services.action_clock import follow_bill_to
            follow_bill_to(ctx.obj)
        pending = ctx.data.get('_attachments')
        if isinstance(pending, list) and pending:
            _link_action_attachments(ctx.obj, pending)
        from apps.core.services.action_links import (append_contact_link,
                                                     auto_schedule_from_parents,
                                                     check_and_reschedule_children)
        # A failure here rises: verbs.after undoes this hook's own work, says so on the save and tells an
        # admin. Caught and logged here, the save stood with the work half done (L9-028).
        if ctx.user_id:
            append_contact_link(ctx.obj, ctx.user_id)
        if (ctx.obj.refs or {}).get('parents'):
            auto_schedule_from_parents(ctx.obj, save=True)
        if 'dt_start' in ctx.data or 'duration' in ctx.data:
            check_and_reschedule_children(ctx.obj, save=True)


class DomainBehaviour(ModelBehaviour):
    """A domain added to a contact starts with the domain of the contact's email, gmail.com
    included, for the person to keep or change (Bill, 2026-12-12: "I do like the idea of auto
    filling it on opening the add record, even if it is gmail"). Nothing makes a domain from an
    email on its own."""

    def before_save(self, ctx: HookContext) -> None:
        obj = ctx.obj
        if ctx.is_update or obj.path or not (getattr(obj, 'config', None) or {}).get('is_new'):
            return
        email = (getattr(obj.contact, 'email', '') or '').strip().lower() if obj.contact_id else ''
        if email.count('@') == 1 and email.split('@')[1]:
            obj.path = email.split('@')[1]


class PhoneBehaviour(ModelBehaviour):
    """A phone number shorter than four digits is refused (moved from Phone.pre_save_hook).
    What is typed is repaired, not refused, when it can be read (Bill, 2026-12-11):
    "6124144211" and "+1612.414.4211" both save as +16124144211 with country code +1, and a
    country code typed "1", "US" or "United States" saves as +1 (format_phone.repair_phone).
    The save says what it changed."""

    def before_save(self, ctx: HookContext) -> None:
        number = ctx.data.get('number')
        if number and len(str(number)) < 4:
            from apps.core.services.door import Refused
            raise Refused(400, 'validation', 'number: too short', 'number: too short')
        if not ({'number', 'country_code'} & set(ctx.changed)):
            return
        from apps.core.services.format_phone import repair_phone
        typed = (ctx.obj.number or '', ctx.obj.country_code or '')
        repaired = repair_phone(*typed)
        if repaired != typed:
            ctx.obj.number, ctx.obj.country_code = repaired
            if typed[0].strip() and repaired[0] != typed[0].strip():
                ctx.messages.append(f"Saved the number '{typed[0].strip()}' as {repaired[0]}.")


class TouchBehaviour(ModelBehaviour):
    """A touch names a known channel and a real org (moved from Touch.pre_save_hook), and its contact is in its
    refs.links as every link is written (Bill, Q903, 2026-12-30: "We can save by contact_ida, but search by contact
    name and store that contact info in rich .refs.links without a migration")."""

    #: The touch's contact named by its ida, for a caller that has no id (an agent, the API). The server finds the
    #: contact and stores what a pick on the screen stores: contact_id, attention, and its element in refs.links.contact.
    SIGNALS = {'_contact_ida': str}

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.services.door import Refused
        self._contact_by_ida(ctx)
        self._contact_in_links(ctx)
        channels = dict(type(ctx.obj).CHANNEL_CHOICES)
        if 'channel' in ctx.data and ctx.data['channel'] not in channels:
            msg = f'channel: must be one of {", ".join(channels.keys())}'
            raise Refused(400, 'validation', msg, msg)
        org_id = ctx.data.get('org_id')
        if org_id:
            from apps.core.serializers.behaviors import validate_org_id
            try:
                validate_org_id(org_id, org_model=ctx.data.get('org_model'))
            except Exception as e:  # noqa: BLE001 — the validator's message is the answer
                msg = str(e.detail[0]) if hasattr(e, 'detail') else str(e)
                raise Refused(400, 'validation', msg, msg)


    @staticmethod
    def _contact_by_ida(ctx: HookContext) -> None:
        """``_contact_ida`` names the touch's contact. Only a contact the caller may read is found, so the answer
        tells an outside login nothing of the others."""
        from apps.core.services.door import Refused
        if '_contact_ida' not in ctx.data:
            return
        ida = str(ctx.data.get('_contact_ida') or '').strip()
        if not ida:
            raise Refused(400, 'contact_ida_empty', 'Not saved: _contact_ida is empty. Send the ida of the contact this '
                          'touch is with, or leave _contact_ida out and send contact_id.', {'field': '_contact_ida'})
        from apps.core.services.record_serialize import visible_queryset
        _cls, rows = visible_queryset('contact', actor=ctx.actor)
        found = list(rows.filter(ida=ida).values_list('pk', flat=True)[:2])
        if len(found) != 1:
            why = (f'{len(found)} contacts have the ida {ida!r}' if found
                   else f'no contact you can open has the ida {ida!r}')
            raise Refused(400, 'contact_ida_not_found', f'Not saved: {why}. Find the contact by name (search contact) '
                          f'and send its id as contact_id, or correct the ida.', {'field': '_contact_ida', 'ida': ida})
        sent = ctx.data.get('contact_id')
        if sent not in (None, '') and str(sent) != str(found[0]):
            raise Refused(400, 'contact_ida_and_id_disagree', f'Not saved: _contact_ida {ida!r} is contact {found[0]} '
                          f'and contact_id is {sent}. Send one of them, or the two for the same contact.',
                          {'field': '_contact_ida', 'ida': ida, 'contact_id': sent})
        ctx.obj.contact_id = found[0]

    @staticmethod
    def _contact_in_links(ctx: HookContext) -> None:
        """The touch's contact is the first element of refs.links.contact, written by the one writer of a link
        (denorm_registry.link_entry: id, ida, attention and the contact's other declared facts), so a touch shows who
        it was with without a query. The element keeps keys that are the link's own (purpose). When the contact
        changes, the element of the one it was goes; the other people linked to the touch stay as they are. A touch
        with no contact, or whose contact is gone, is left as it is."""
        obj = ctx.obj
        was = ctx.was.get('contact_id') if ctx.is_update else None
        if not obj.contact_id:
            return
        from apps.core.models import Contact
        from common.denorm_registry import get_denorm_fields, link_entry
        contact = Contact.objects.filter(pk=obj.contact_id).first()
        if contact is None:
            return
        refs = obj.refs if isinstance(obj.refs, dict) else {}
        links = refs.get('links') if isinstance(refs.get('links'), dict) else {}
        listed = [e for e in (links.get('contact') if isinstance(links.get('contact'), list) else [])]

        def names(element, contact_id) -> bool:
            return isinstance(element, dict) and str(element.get('id')) == str(contact_id)
        own = next((e for e in listed if names(e, obj.contact_id)), {})
        declared = {f.strip() for f in get_denorm_fields('contact')} | {'id'}
        entry = {**{k: v for k, v in own.items() if k not in declared}, **link_entry(contact, 'contact')}
        rest = [e for e in listed if not names(e, obj.contact_id)
                and not (was and str(was) != str(obj.contact_id) and names(e, was))]
        after = [entry, *rest]
        if after == listed:
            return
        obj.refs = {**refs, 'links': {**links, 'contact': after}}


# ── helpers moved off the models ──────────────────────────────────────

def _link_action_attachments(obj, pending) -> None:
    """Attachments named on the payload become LinkageEntry rows (moved from Action.post_save_hook):
    the action's group is written again whole."""
    from apps.docs.models import LinkageEntry
    existing = LinkageEntry.objects.filter(model_name='action', record_id=obj.id)
    first = existing.first()
    group_id = first.group_id if first else LinkageEntry.next_group_id()
    existing.delete()
    LinkageEntry.objects.create(group_id=group_id, model_name='action', record_id=obj.id, purpose='attachment',
                                name=f'Action {obj.id} attachments', role='parent')
    for doc_id in pending:
        LinkageEntry.objects.create(group_id=group_id, model_name='document', record_id=int(doc_id), purpose='attachment',
                                    name=f'Attachment for Action {obj.id}', role='child')


def _register_defaults() -> None:
    register('setting', SettingBehaviour())
    register('log', LogBehaviour())
    register('pending', PendingBehaviour())
    register('report', ReportBehaviour())
    register('action', ActionBehaviour())
    register('domain', DomainBehaviour())
    register('phone', PhoneBehaviour())
    register('touch', TouchBehaviour())


_register_defaults()
