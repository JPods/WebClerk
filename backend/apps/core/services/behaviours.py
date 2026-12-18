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
never has to be called — the verb calls it. Either moment may raise ``Refused`` to stop the
verb with a coached message and a code; an after hook may add a note to
``ctx.messages`` for the caller. The user hooks (Report rules) run after the code hook at
each moment — see ``verbs.py``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
import functools
from typing import Optional, Any, Dict, FrozenSet, List, Optional, Tuple

console_logger = logging.getLogger('console')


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
                          "document line that moved it or save a count workorder (Adjust Inventory); "
                          "either writes a new Pending.", {'id': ctx.obj.pk, 'fields': changed})

    def before_delete(self, ctx: HookContext) -> None:
        from apps.core.models.pending import CASH_PURPOSES
        from apps.core.services.door import Refused
        if ctx.obj.purpose in CASH_PURPOSES:
            return
        raise Refused(409, 'pending_is_permanent',
                      "A Pending is permanent: it is the record of what changed, or of work still "
                      "to do. To undo a stock movement, change the document line that made it or "
                      "save a count workorder (Adjust Inventory).",
                      {'id': ctx.obj.pk, 'purpose': ctx.obj.purpose})


class ReportBehaviour(ModelBehaviour):
    """A report keeps config.log.count recent uses on metadata.used (services/report_use.py):
    a whole number 0..200, refused with coaching otherwise (Bill, 2026-11-29: "Perhaps we allow
    the users to set a report.config.log.count"). The stack itself no save changes
    (save.SERVER_KEPT_LEAVES)."""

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
    rate and the item. With no order the time is tracked and not billed (Bill, 2026-12-16:
    "not allowing to track to a customer without an order is helpful when working on other
    actions to a customer that are not directly billable"; "We can offer but not force")."""
    bill = obj.config.get('billable') if isinstance(obj.config, dict) else None
    if not isinstance(bill, dict):
        return
    from apps.core.services.door import Refused
    ida = str(bill.get('ida') or '').strip()
    if not ida:
        bill.update(ida='', record_id=None, order_line=None, is_billable=False)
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

    def before_save(self, ctx: HookContext) -> None:
        """An action's project is its project_id; project_name and project_ida are the project's,
        copied here so a list can show and group by them. Choosing a project fills both; a name
        typed or sent alone that is one project's name takes that project, and one that is no
        project's is kept as a bare name with no project (Bill, 2026-12-11: "project_name does
        not query to offer existing projects": the form now searches projects by project_id)."""
        obj = ctx.obj
        # A clock span that names no one is the one saving it: the clock in the browser sends
        # no person, and time nobody owns cannot be put on anyone's week (2026-12-14).
        times = obj.config.get('times') if isinstance(obj.config, dict) else None
        if isinstance(times, dict) and ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
            for span in times.get('entries') or []:
                if isinstance(span, dict) and not span.get('who'):
                    span['who'] = ctx.actor.user_id
        # Where a span went on a week sheet is the server's to say (time_sheet~link): a save
        # carries each span's stored link, whatever the form holding the action sent.
        if isinstance(times, dict) and ctx.is_update:
            was = (((ctx.was or {}).get('config') or {}).get('times') or {}).get('entries') or []
            kept = {s.get('id'): s.get('linked') for s in was if isinstance(s, dict) and s.get('id')}
            for span in times.get('entries') or []:
                if isinstance(span, dict):
                    if kept.get(span.get('id')):
                        span['linked'] = kept[span.get('id')]
                    else:
                        span.pop('linked', None)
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
        if not ({'project_id', 'project_name'} & set(ctx.changed)):
            return
        from apps.core.services.door import Refused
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
        pending = ctx.data.get('_attachments')
        if isinstance(pending, list) and pending:
            note = _link_action_attachments(ctx.obj, pending)
            if note:
                ctx.messages.append(note)
        from apps.core.services.action_links import (append_contact_link,
                                                     auto_schedule_from_parents,
                                                     check_and_reschedule_children)
        if ctx.user_id:
            try:
                append_contact_link(ctx.obj, ctx.user_id)
            except Exception as e:  # noqa: BLE001
                console_logger.error("[SAVE] Failed to append contact link: %s", e)

        try:
            refs = getattr(ctx.obj, 'refs', {}) or {}
            if isinstance(refs, dict) and refs.get('parents'):
                scheduled = auto_schedule_from_parents(ctx.obj, save=True)
                if scheduled.get('updated'):
                    console_logger.info("[SAVE] Auto-scheduled action %s to %s",
                                        ctx.obj.id, scheduled.get('dt_start'))
        except Exception as e:  # noqa: BLE001
            console_logger.error("[SAVE] Failed to auto-schedule action: %s", e)

        try:
            if 'dt_start' in ctx.data or 'duration' in ctx.data:
                rescheduled = check_and_reschedule_children(ctx.obj, save=True)
                if rescheduled:
                    console_logger.info("[SAVE] Rescheduled %s children of action %s",
                                        len(rescheduled), ctx.obj.id)
        except Exception as e:  # noqa: BLE001
            console_logger.error("[SAVE] Failed to cascade reschedule children: %s", e)


class CommunicationBehaviour(ModelBehaviour):
    """An email, phone, address or domain saved by a contact links back to them."""

    def after_save(self, ctx: HookContext) -> None:
        from apps.core.models import Contact
        from apps.core.services.save_contact_linking import (link_comm_to_contact,
                                                             link_obj_to_contact)
        from common.denorm_registry import get_denorm_fields

        user = ctx.user
        if user is None or not getattr(user, 'is_authenticated', False):
            return
        contact = Contact.objects.filter(pk=getattr(user, 'pk', None)).first()
        if not contact:
            return

        bucket = ctx.model_key.lower()
        fields = get_denorm_fields(bucket)
        ctx.linked = link_comm_to_contact(ctx.obj, contact, bucket, fields)

        if not getattr(contact, '_refs_pending_save', False):
            return
        try:
            contact.save(update_fields=['refs', 'version', 'dt_modified'])
            contact.refresh_from_db()
            if link_obj_to_contact(ctx.obj, contact):
                ctx.obj.save(update_fields=['refs', 'version', 'dt_modified'])
            from common.refs.links import ensure_bidirectional
            ensure_bidirectional(contact, ctx.obj, kind='contact')
        except Exception as e:  # noqa: BLE001
            console_logger.error("[SAVE] Error saving deferred contact refs: %s", e)
        finally:
            try:
                delattr(contact, '_refs_pending_save')
            except Exception:  # noqa: BLE001
                pass


class DomainBehaviour(CommunicationBehaviour):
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


class PhoneBehaviour(CommunicationBehaviour):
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
    """A touch names a known channel and a real org (moved from Touch.pre_save_hook)."""

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.services.door import Refused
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


# ── helpers moved off the models ──────────────────────────────────────

def _link_action_attachments(obj, pending) -> Optional[str]:
    """Attachments named on the payload become LinkageEntry rows (moved from
    Action.post_save_hook)."""
    try:
        from apps.docs.models import LinkageEntry
        from django.db import transaction

        with transaction.atomic():
            # Get or create a group ID for this action's attachments
            existing_entries = LinkageEntry.objects.filter(
                model_name='action',
                record_id=obj.id
            )
            
            if existing_entries.exists():
                # Use existing group
                group_id = existing_entries.first().group_id
                # Remove existing entries for this action
                existing_entries.delete()
            else:
                # Create new group
                group_id = LinkageEntry.next_group_id()

            # Create entry for the action
            LinkageEntry.objects.create(
                group_id=group_id,
                model_name='action',
                record_id=obj.id,
                purpose='attachment',
                name=f'Action {obj.id} attachments',
                role='parent'
            )

            # Create entries for each document
            for doc_id in pending:
                try:
                    doc_id_int = int(doc_id)
                    LinkageEntry.objects.create(
                        group_id=group_id,
                        model_name='document',
                        record_id=doc_id_int,
                        purpose='attachment',
                        name=f'Attachment for Action {obj.id}',
                        role='child'
                    )
                except (ValueError, TypeError):
                    continue

    except Exception as e:
        console_logger.error(f"[SAVE] action Failed to create attachment linkages: {e}")
        return f"Failed to link attachments: {str(e)}"
    return None


def _register_defaults() -> None:
    register('setting', SettingBehaviour())
    register('log', LogBehaviour())
    register('pending', PendingBehaviour())
    register('report', ReportBehaviour())
    register('action', ActionBehaviour())
    for comm in ('email', 'address'):
        register(comm, CommunicationBehaviour())
    register('domain', DomainBehaviour())
    register('phone', PhoneBehaviour())
    register('touch', TouchBehaviour())


_register_defaults()
