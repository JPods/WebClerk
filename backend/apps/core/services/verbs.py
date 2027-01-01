"""The channel verbs — one door per verb, one structure per verb.

Bill, 2026-09-24 (Channel_Inheritance.png, then "REST only"): every channel reaches a verb
through ``/wcapi/<model>/[<id>/][<command>/]`` — the HTTP method names get, save and
delete (views/channel_view.py) — and every verb runs the same structure:

    code before → user before → base service → code after → user after

The base service is one function for every model (``save_record``, ``delete_record``).
The code hooks are the model's ``ModelBehaviour`` (behaviours.py); the user hooks are the
one Report in the slot ``<model>.<verb>_<pre|post>`` (report_hooks.py). Hooks are
automatic: no caller invokes one and nothing skips one. A caller who wants a hook to
behave a particular way says so in the payload, as underscore signals the hook reads.
An after hook runs only when the base succeeded.

A verb is added here, never by writing a URL. The route-shape test holds every
``wcapi/`` route to the REST shape. Plan: Allie ``readmes/assessments/2026-09-24-one-route-per-verb.md``.
"""
from __future__ import annotations

import contextvars
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from django.db import transaction

from apps.core.services import cost_by_hand, cost_log
from apps.core.services.behaviours import HookContext, behaviour_for
from apps.core.services.door import Actor, Refused, acts

console_logger = logging.getLogger('console')


def _save(actor: Actor, model_key: str, payload: dict):
    from apps.core.services.save import save_record
    return save_record(actor, payload, model_key=model_key)


def _new(actor: Actor, model_key: str, payload: dict):
    from apps.core.services.new import new_record
    return new_record(actor, model_key, payload)


def _get(actor: Actor, model_key: str, payload: dict):
    from apps.core.services.get import read
    record_id = payload.pop('id', None)
    return read(actor, model_key, record_id, payload)


def _delete(actor: Actor, model_key: str, payload: dict):
    from apps.core.services.delete import delete_record
    return delete_record(actor, model_key, payload.get('id'))


def _command(verb: str):
    def base(actor: Actor, model_key: str, payload: dict):
        return run_command(actor, verb, model_key, payload.pop('id', None), payload)
    return base


#: The closed list. The commands join as their base services are built: pay, refund and
#: receive (cash), to_<model> (documents), allocate and release (items) are; recalc, run,
#: export and import are to come. There is no reserve (Bill: no reservation at this time)
#: and no adjust (an adjustment is a workorder, saved like any document).
VERBS: Dict[str, Callable[[Actor, str, dict], Any]] = {
    'get': _get,
    'new': _new,
    'save': _save,
    'delete': _delete,
    'pay': _command('pay'),
    'charge_preview': _command('charge_preview'),   # cash~charge_preview: the surcharge and total, before the pay; writes nothing
    'refund': _command('refund'),
    'refund_preview': _command('refund_preview'),   # cash~refund_preview: what is left, and an amount's parts in proportion; writes nothing (Q819)
    'settle_refund': _command('settle_refund'),     # cash~settle_refund: what the processor shows of an unanswered refund (Q789)
    'settle_charge': _command('settle_charge'),     # cash~settle_charge: the same of an unanswered card charge
    'applied': _command('applied'),                 # cash|invoice|receipt~applied: what may be unapplied; writes nothing
    'unapply': _command('unapply'),                 # cash|invoice|receipt~unapply: one application taken back, with a reason (Q787)
    'journal_entry': _command('journal_entry'),     # gl_account~journal_entry: a balanced manual entry (accounts/services/manual_entry.py)
    'reverse_entry': _command('reverse_entry'),     # gl_journal~reverse_entry: its exact opposite, linked to it (Q788)
    'receive': _command('receive'),
    # to_<model>: the one way a document is made from a document (Bill, 2026-11-29), each pair a
    # row in the registry (transactions/services/convert/convert.py PAIRS): quote~to_order,
    # quote~to_invoice, order~to_invoice, order~to_purchase, purchase~to_receipt.
    'to_order': _command('to_order'),
    'to_invoice': _command('to_invoice'),
    'to_purchase': _command('to_purchase'),
    'to_receipt': _command('to_receipt'),
    'to_action': _command('to_action'),         # question_answer~to_action: the work a question needs (question_commands.py)
    'ask_set': _command('ask_set'),             # <record>~ask_set: a checklist asked on it (docs/services/checklists.py)
    'sign_off': _command('sign_off'),           # <record>~sign_off: a checklist round, or the record, signed
    'agent_sign_off': _command('agent_sign_off'),   # setting~agent_sign_off: whether an agent login may sign off
    'tally': _command('tally'),                 # document~tally: how each question of a set was answered
    'guess': _command('guess'),                 # question_answer~guess: a best guess, before the answer
    'answer': _command('answer'),               # question_answer~answer: the one asked answers
    'score': _command('score'),                 # question_answer~score: a guess marked against the answer
    'allocate': _command('allocate'),
    'unallocate': _command('unallocate'),
    'value_found': _command('value_found'),     # item~value_found: the cost of found stock in at 0 (found_stock_cost.py)
    'publish': _command('publish'),             # item~publish: an unpublished item released to general view (item_publish.py)
    'apply_balance': _command('apply_balance'),
    'add_cash': _command('add_cash'),
    'populate_commission': _command('populate_commission'),   # quote|order|invoice~populate_commission: from its customer's reps
    'acknowledge_credit': _command('acknowledge_credit'),   # quote|order|invoice~acknowledge_credit: over the limit, and a person says go on
    'credit_memo': _command('credit_memo'),     # invoice~credit_memo: the credit memo of an invoice, at its prices (credit_memo.py)
    'transfer_credit': _command('transfer_credit'),   # invoice~transfer_credit: a credit memo's credit used on another invoice
    # Import on one route (plan §17.13): Alice's pre-import, the approvals, the import.
    'preview': _command('preview'),
    'approve': _command('approve'),
    'import': _command('import'),
    # Posting is a command on the document (Bill, 2026-09-28: workorders journalize on command;
    # 2026-09-30: a received receipt posts the payable and its layers' value).
    'journalize': _command('journalize'),
    'spread': _command('spread'),               # a receipt's charges onto its lines (landed_spread.py)
    'unjournalize': _command('unjournalize'),   # kept, and glaring (Bill, 2026-09-26; §16d)
    'force_balance': _command('force_balance'), # an adjusting row balances its journal entry (journal_commands.py)
    'expand': _command('expand'),               # a build line's BOM into lines (workorder plan)
    'complete': _command('complete'),           # the document is finished: a build moves its stock, all or
                                                # nothing; an order's open lines completed as the complete
                                                # tick completes them, after two confirmations (order_commands.py)
    'pack': _command('pack'),                   # order~pack: weighed, counted, invoiced; its packages kept (order_commands.py)
    'tracking': _command('tracking'),           # package~tracking: its number, carrier, dates and freight (fulfillment/packages.py)
    'insure': _command('insure'),               # package~insure: what it is insured for, a claim, the premium
    'void': _command('void'),                   # package~void: an open package given up; its goods are the order's again
    'void_label': _command('void_label'),       # package~void_label: its carrier label voided, by the carrier or by hand with a reason
    'barcode': _command('barcode'),             # package~barcode: its tag number as bars, for the printed tag; writes nothing
    'packing': _command('packing'),             # order~packing: what the packing screen shows; writes nothing
    'pick': _command('pick'),                   # order~pick: the lines to pick and their bins; writes nothing
    'packed': _command('packed'),               # order~packed: what this shipment holds, for its slip; writes nothing
    'issue': _command('issue'),                 # serial~issue: to a customer on an invoice (serial_commands.py)
    'return': _command('return'),               # serial~return: back from the customer, waiting for inspection
    'claim': _command('claim'),                 # serial~claim: a warranty claim, an Action (serial_service.py)
    'service': _command('service'),             # serial~service: a service Action on the unit (serial_service.py)
    'resolve': _command('resolve'),             # serial~resolve: the unit's outcome; its claim and service done
    'invite': _command('invite'),               # contact~invite: the link to choose a password (invitation.py)
    'uninvite': _command('uninvite'),           # contact~uninvite: an unused invitation is withdrawn
    'delink': _command('delink'),               # contact~delink: off its customer or vendor, on a confirm (contact_delink.py)
    'serials': _command('serials'),               # <line>~serials: a serialized line's units (line_serials.py)
    'email_document': _command('email_document'),   # invoice|order|quote~email_document: its email, now, because a person asked (Q835)
    'unsent_emails': _command('unsent_emails'),   # contact~unsent_emails: one's own; writes nothing (unsent_emails.py)
    'send_email': _command('send_email'),         # contact~send_email: send one of them
    'dismiss_email': _command('dismiss_email'),   # contact~dismiss_email: leave one, or all, unsent
    'comment': _command('comment'),             # action~comment: one entry added to comments.public (action_comment.py)
    'assign': _command('assign'),               # serial~assign: the customer places the unit with their own customer (serial_assign.py)
    'stock': _command('stock'),                 # serial~stock: a new unit enters stock (serial_receive.py)
    'recalc': _command('recalc'),               # <document>~recalc / <line>~recalc: totals from the lines
    'reprice': _command('reprice'),             # <line>~reprice: priced again by customer and level
    'close': _command('close'),                 # <document>~close: released and closed; an order cancels only
    'reassign': _command('reassign'),           # project~reassign: Actions moved onto the project, each through the door
    'clone': _command('clone'),                 # <any>~clone: a fresh copy made through the door (record_clone.py)
    'fulfill': _command('fulfill'),             # action~fulfill: units counted against a backorder
    'score': _command('score'),                 # vendor~score: the scorecard computed and kept
    'clear': _command('clear'),                 # document~clear: Athena's review, then the file is served
    'share': _command('share'),                 # document~share: a private link for someone with no login (docs/share_links.py)
    'shares': _command('shares'),               # document~shares: the document's private links; writes nothing
    'unshare': _command('unshare'),             # document~unshare: cancel one of them, at once
    'reject': _command('reject'),               # document~reject: Athena refuses it; never served
    'lock': _command('lock'),                   # a person locks a document (Bill, 2026-09-29)
    'unlock': _command('unlock'),               # an admin or superuser lifts it
    'totals': _command('totals'),               # what a document's unsaved edits will total; writes nothing
    'adjustment_preview': _command('adjustment_preview'),   # workorder~adjustment_preview: what an inventory adjustment moves and posts; writes nothing (Q847)
    'journal_preview': _command('journal_preview'),   # the journal entry a document makes; writes nothing
    # A model's calculated fields, on its definition (a wc:model Setting): define or remove one,
    # and what one can be made of (Bill, 2026-11-01; services/calculated.py).
    'calculated': _command('calculated'),
    'calculated_offer': _command('calculated_offer'),   # writes nothing
    'layout_reset': _command('layout_reset'),           # one part of a model's layout back to the code's (core/layouts)
    'hold': _command('hold'),          # edit hold (services/edit_hold.py): writes nothing to the record
    'release': _command('release'),
    'parade_feedback': _command('parade_feedback'),     # a parade's Keep/Modify/Don't Need on a model (services/parade.py) or a report (report_parade.py)
    'from_contact': _command('from_contact'),
    'athena_token': _command('athena_token'),   # connection~athena_token: keep WC_HQ's token where no read shows it
    'keys': _command('keys'),                   # connection~keys: which keys are set, never a value; writes nothing
    'keep_keys': _command('keep_keys'),         # connection~keep_keys: the company's own keys (sync/services/connection_key_commands.py)
    'reveal_key': _command('reveal_key'),       # connection~reveal_key: one key's value, to a superuser's own login, logged
    # A flight-simulator exercise, on demo data only (services/exercise.py)
    'start': _command('start'),                 # setting~start: make the exercise's record
    # The clock on an action: it writes time entries (services/action_clock.py)
    'clock_in': _command('clock_in'),
    'time_waiting': _command('time_waiting'),
    'add_time': _command('add_time'),
    'apply_time': _command('apply_time'),       # invoice~apply_time: late hours applied by hand to a line (Q479)
    'time_line': _command('time_line'),
    'apply': _command('apply'),                 # time_sheet~apply: a My Week line's approved hours to its document         # order~time_line: the order's line of an item for hours (Q529)
    'clock_out': _command('clock_out'),
    'clock_change': _command('clock_change'),   # correct a span, or add a past one
    'clock_remove': _command('clock_remove'),
    'clocks': _command('clocks'),               # contact~clocks: one's own running clocks; writes nothing
    # A person's week (transactions/services/time_sheet.py)
    'week': _command('week'),                   # time_sheet~week: what My Week shows; writes nothing
    # A correction Alice proposed (ai_assistant/services/data_cleanup.py; Bill, 2026-12-25, Q640)
    'confirm': _command('confirm'),             # alice_observation~confirm: the proposed value saved, through the door
    'refuse': _command('refuse'),               # alice_observation~refuse: nothing written, not proposed again
}

#: Which model answers which command, and the base service that does it. A command is
#: registered by the app that owns its model (apps.py ready), so core names no app.
#: ``needs_record``: POST /wcapi/<model>/<id>/<command>/; otherwise the command names no
#: record (receive: /wcapi/<model>/_receive/<provider>/ — the record is in the body).
COMMANDS: Dict[tuple, dict] = {}


@dataclass(frozen=True)
class Holds:
    """What a part of a command's answer holds of one model: a row, or a list of rows.

    A command builds its own answer, in its own words, so the door cannot tell from a key whose
    value it carries. The command says so here, once, and the door does the rest for every caller
    (field_projection.command_answer): nothing leaves that is not declared.

    ``model``  the model the part is of. A key of the part that names one of that model's columns
               needs no declaring: it leaves as a read of that model would let it.
    ``of``     the key of a row that names its model, when the rows are of several (the purchases
               and work orders made from an order). Each row is then judged as a row of the
               model it names, and ``model`` is only the first of them.
    ``by``     the key of the part that holds the row's id. Given, a row the caller could not read
               is left out. Not given, the part is of no stored row (a preview, a sum).
    ``mine``   the key of the part that holds the contact the row belongs to. A row that is the
               caller's own (their own clock time) is theirs to read whole, whatever their role
               reads of other people's.
    ``says``   the command's own words: a count, a message, a yes or no, an id it made. Plain
               values, or a list of them. Never a figure of a record.
    ``tells``  the command's own words that have a shape of their own (what an exercise made,
               by model). As ``says``: never a figure of a record.
    ``shows``  key -> the leaf of ``model`` it is, or is worked out from. It leaves only to a
               caller whose view list names that leaf (a line's below-floor flag is its margin).
               ``other_model:leaf`` when the figure is another model's (a pick line's bin is
               the item's stock).
    ``names``  key -> model: the key holds the id of a record of another model, which the row is
               about (the order an hour is meant for). A row that names a record the caller could
               not read is left out.
    ``holds``  key -> Holds: what the part nests of another model.
    ``needed`` a caller whose role views nothing of ``model`` is refused the command: reading it
               is what the command is for (a journal preview is its GL entries).
    """
    model: str
    of: str = ''
    by: str = ''
    mine: str = ''
    says: Tuple[str, ...] = ()
    tells: Tuple[str, ...] = ()
    shows: Mapping[str, str] = field(default_factory=dict)
    names: Mapping[str, str] = field(default_factory=dict)
    holds: Mapping[str, 'Holds'] = field(default_factory=dict)
    needed: bool = False

    def nested(self):
        """This part and every part under it."""
        yield self
        for part in self.holds.values():
            yield from part.nested()


#: What any command's refusal may carry, with the leaf of the command's model it is: a document
#: that is locked refuses every command on it with its lock entry (document_lock).
EVERY_REFUSAL_SHOWS = {'lock': 'metadata.health.lock'}
#: What the door posts when a party's document or payment is saved: the party's ledger rows, and
#: its balances on the organization.
PARTY_POSTS = ('ledger', 'customer')
#: What the door posts when a contact is saved: its addresses, phones, emails, domains and
#: touches, and its organization's list of people.
CONTACT_POSTS = ('contact', 'address', 'phone', 'email', 'domain', 'touch', 'customer')
#: What making a document posts: its number (a Setting's counter) and its items' quantities.
NEW_DOCUMENT_POSTS = ('setting', 'item')


def command_spec(model_key: str, base: Callable, *,
                 needs_record: bool = True, public: bool = False,
                 admit: Optional[Callable] = None, unseen: str = '', roles: Optional[Tuple[str, ...]] = None,
                 says: Tuple[str, ...] = (), tells: Tuple[str, ...] = (),
                 shows: Optional[Mapping[str, str]] = None,
                 holds: Optional[Mapping[str, Holds]] = None, refused: Optional[Holds] = None,
                 writes: Tuple[str, ...] = (), makes: Tuple[str, ...] = (),
                 posts: Tuple[str, ...] = ()) -> dict:
    """One command as the registry holds it. What each word means is in register_command."""
    if unseen and admit is None:
        raise ValueError('unseen belongs to a command with admit: every other one finds its record through what the caller sees.')
    return {'base': base, 'needs_record': needs_record, 'public': public, 'admit': admit, 'unseen': unseen,
            'roles': tuple(roles) if roles is not None else None,
            'answer': Holds(model_key, says=tuple(says), tells=tuple(tells), shows=dict(shows or {}), holds=dict(holds or {})),
            'refused': refused or Holds(model_key), 'writes': tuple(writes), 'makes': tuple(makes),
            'posts': tuple(posts)}


def register_command(model_key: str, verb: str, base: Callable, **declared) -> None:
    """``needs_record``: POST /wcapi/<model>/<id>/<command>/; otherwise the command names no
    record. ``public``: admitted for the anonymous actor (a payment provider's event).

    ``admit(actor) -> bool``: named actors this one command admits though their role does not
    edit the model, or not that record (an employee who scores a vendor they may only read). The
    record must still be one they see, which the door checks. Everyone else is gated as usual;
    the base still decides what they may do.

    ``unseen``: why an admitted actor also reaches a record they do not see (Alice and Athena, on
    a staff-only bundle). Said by name, never by omission; the base then says which records
    (L9-005). tests/test_admitted_commands.py holds the list.

    ``roles``: the only roles the command is open to (Q553: journalize is accounting's and an
    admin's). An editable field on the record does not open it to anyone else (Q573).

    ``says``, ``tells``, ``shows``, ``holds``: what the answer carries beside the record's own columns, as
    ``Holds`` describes for the command's own model.

    ``refused``: what the details of the command's refusals hold, as a ``Holds`` of the
    command's model. A refusal coaches with plain words, which need no declaring; rows of
    records (the invoices that stop an order closing) leave only as declared here, to a caller
    who could read them (field_projection.refusal_answer).

    ``writes``: the other models whose records the command changes on the caller's word (the
    payments apply_balance moves, the hours add_time bills). The caller's role must edit each,
    or the command is refused before it runs; the command picks its rows from
    ``changeable(actor, model)``, the rows the caller could change by a save.

    ``makes``: the other models the command makes a new record of on the caller's word (the
    invoice order~to_invoice and order~pack make; Q669). The caller's role must have the create
    right on each, or the command is refused before its base runs: a role that may not make an invoice
    by hand does not make one by converting an order.

    ``posts``: the other models the command's own bookkeeping writes, which no caller edits by
    hand (a pending, a ledger row, a GL entry, a stock layer)."""
    if verb not in VERBS:
        raise ValueError(f'{verb} is not in VERBS; add it there first.')
    if (model_key, verb) in COMMANDS:
        # One name, one meaning: a second registration once won silently — 'release' meant
        # "give allocated stock back" on item and "drop my edit hold" everywhere else, and every
        # item form's hold/release pair got a 500 (found 2026-11-03).
        raise ValueError(f'{model_key} already has a command {verb!r}; one name, one meaning.')
    COMMANDS[(model_key, verb)] = command_spec(model_key, base, **declared)


def changeable(actor: Actor, model_key: str, verb: str = 'save'):
    """The rows of a model this actor could change through the save door: the rows the role
    sees, inside its edit scope, and none at all when the role edits nothing on the model. Our
    own code is not a caller and gets every row. The one place a command picks another model's
    records from, and where run_command finds its own. ``verb``: the rows for that command instead
    (role_filter.edit_scope_q)."""
    from apps.core.services.door import resolve_model
    from apps.core.services.record_serialize import visible_queryset
    model_cls, model_key, _norm = resolve_model(model_key)
    if not actor.is_guarded:
        return model_cls.objects.all()
    from apps.core.services.role_filter import edit_scope_q, get_user_filter_config
    if not (get_user_filter_config(actor, model_key) or {}).get('edit'):
        return model_cls.objects.none()
    rows = model_cls.objects.filter(pk__in=visible_queryset(model_key, actor=actor)[1].values('pk'))
    within = edit_scope_q(actor, model_key, verb)
    return rows if within is None else rows.filter(within)


class UndeclaredAnswer(Exception):
    """A command answered with a key its registration does not declare. A fault in the command,
    never the caller's: it is raised inside the command's transaction, so nothing is kept."""


@acts
@cost_log.in_act
def run_command(actor: Actor, verb: str, model_key: str, record_id, payload: dict):
    """A command on a record: code before → user before → base → flush → code after → user
    after, in one transaction, on the record locked. The base may register work for after
    the commit (a gateway call) with ``transaction.on_commit``; nothing it registers runs if
    the command is refused.

    Who may: the record must be one the actor can see, and their role must edit the model
    — a command changes the record as a save does (``admit`` and ``unseen`` in register_command
    say who is let past which). A public command (receive) is admitted
    for the anonymous actor on exactly that model and verb (plan §11.7d).
    """
    from apps.core.services.unit_of_work import flush, unit_of_work
    spec = COMMANDS.get((model_key, verb))
    if spec is None:
        commands = sorted(v for m, v in COMMANDS if m == model_key)
        if verb.startswith('to_'):
            made = [c for c in commands if c.startswith('to_')]
            a = lambda word: f"{'an' if word[:1] in 'aeiou' else 'a'} {word}"  # noqa: E731
            raise Refused(404, 'unknown_pair',
                          f'{a(model_key).capitalize()} is not made into {a(verb[3:])}. '
                          + (f'{a(model_key).capitalize()} becomes: ' + ', '.join(f'{model_key}~{c}' for c in made) + '.'
                             if made else f'Nothing is made from {a(model_key)}.'),
                          {'pairs': [f'{model_key}~{c}' for c in made]})
        raise Refused(404, 'unknown_command', f'{model_key} has no command {verb!r}.',
                      {'commands': commands})
    if actor.kind == 'public' and not spec['public']:
        raise Refused(401, 'authentication_required', 'Sign in to do that.', verb)
    from apps.core.services import access
    if access.is_portal(actor) and (model_key, verb) not in access.PORTAL_COMMANDS:
        # Edit rights on a model admitted every command on it: a customer who may pay
        # could also refund (Bill, 2026-09-28: customers order, pay and ask for support).
        raise Refused(403, 'command_not_permitted',
                      f'{verb} on a {model_key} is done by company staff. '
                      f'Ask for it with a support request.', {'command': verb})

    if actor.is_guarded:
        _may_run(actor, verb, model_key, spec)

    with transaction.atomic(), unit_of_work():
        admitted = bool(spec.get('admit')) and spec['admit'](actor)
        obj = (_command_record(actor, verb, model_key, record_id, admitted=admitted,
                               unseen=admitted and bool(spec.get('unseen')))
               if spec['needs_record'] else None)
        if actor.is_guarded:
            _may_make(actor, verb, model_key, spec)
        ctx = HookContext(actor=actor, verb=verb, model_key=model_key, obj=obj,
                          data=dict(payload or {}), is_update=obj is not None)
        try:
            before(ctx)
            result = spec['base'](ctx)
            flush()
            if ctx.obj is not None and ctx.obj.pk is not None:
                ctx.obj.refresh_from_db()
            after(ctx)
        except Refused as refusal:
            # What a refusal tells is an answer too: the same projection, in this one place.
            from apps.core.services.field_projection import refusal_answer
            refusal.details = refusal_answer(actor, model_key, verb, refusal.details, refusal.message)
            refusal.extra = refusal_answer(actor, model_key, verb, refusal.extra, {})
            raise
        _process_note(ctx, result)
        _declared(model_key, verb, spec, result)
    return result


def _declared(model_key: str, verb: str, spec: dict, result) -> None:
    """Every key of the answer is one the registration declares, or the command is undone. The
    door shows a caller only what is declared (field_projection.command_answer), so a key added
    to an answer and not to its registration is a fault found here, by the first test that runs
    the command, and not a value that reaches someone."""
    if result is None:
        return
    from apps.core.services.field_projection import undeclared_in
    answer = {k: v for k, v in result.items() if k != 'process_note'} if isinstance(result, dict) else result
    missing = undeclared_in(spec['answer'], answer)
    if missing:
        raise UndeclaredAnswer(
            f'{model_key}~{verb} answered with {", ".join(missing)}, which its registration does not '
            f'declare. Say what each is in register_command (says, shows or holds; verbs.Holds).')


def _may_make(actor: Actor, verb: str, model_key: str, spec: dict) -> None:
    """The caller may create each record the command makes (``makes``). Asked once the record is
    found to be theirs to change, so a caller who may not change the order is told that first."""
    from apps.core.services.role_filter import can_create
    unmade = [m for m in spec.get('makes') or () if not can_create(actor, m)]
    if unmade:
        a = lambda word: f"{'an' if word[:1] in 'aeiou' else 'a'} {word}"  # noqa: E731
        raise Refused(403, 'create_not_permitted',
                      f'{verb} on {a(model_key)} makes {" and ".join(a(m) for m in unmade)}, which your role may '
                      f'not create. Ask someone whose role does.', {'command': verb, 'makes': unmade})


def open_to(actor: Optional[Actor], verb: str, model_key: str) -> bool:
    """Whether a command's own role list admits this actor: what a page asks before it offers the
    command. The list is the registration's (register_command, ``roles``), and _may_run refuses by it."""
    roles = COMMANDS[(model_key, verb)].get('roles')
    return actor is not None and (not actor.is_guarded or roles is None or actor.role in roles)


def _may_run(actor: Actor, verb: str, model_key: str, spec: dict) -> None:
    """What a command's registration asks of its caller, checked before the record is read or
    locked: the roles it is open to, the models its answer is for, the models it changes."""
    from apps.core.services.role_filter import get_allowed_fields, get_user_filter_config
    roles = spec.get('roles')
    if not open_to(actor, verb, model_key):
        whose = ', '.join(r for r in roles if r != 'superuser')
        raise Refused(403, 'command_not_permitted',
                      f'{verb} on a {model_key} is done by ' + (f'these roles: {whose}. Ask someone who has one of them.'
                                                                if whose else 'a superuser only.'), {'command': verb, 'roles': list(roles)})
    unread = sorted({part.model for part in spec['answer'].nested()
                     if part.needed and not get_allowed_fields(actor, part.model, mode='view')})
    if unread:
        raise Refused(403, 'command_not_permitted',
                      f'{verb} on a {model_key} shows {" and ".join(unread)} values, which your '
                      f'role does not read. Ask an admin, or someone whose role does.',
                      {'command': verb, 'reads': unread})
    unwritten = [m for m in spec.get('writes') or ()
                 if not (get_user_filter_config(actor, m) or {}).get('edit')]
    if unwritten:
        raise Refused(403, 'edit_not_permitted',
                      f'{verb} on a {model_key} changes {" and ".join(unwritten)} records, which '
                      f'your role may not change. Ask someone whose role does.',
                      {'command': verb, 'writes': unwritten})


#: Commands that write nothing, or that write their own process comment.
NO_PROCESS_NOTE = frozenset({'email_document', 'unsent_emails', 'send_email', 'dismiss_email', 'comment', 'clocks', 'week', 'charge_preview', 'refund_preview', 'adjustment_preview', 'applied', 'time_waiting', 'shares', 'tally', 'hold', 'release', 'journal_preview', 'totals', 'packed', 'packing', 'pick', 'barcode', 'keys', 'parade_feedback', 'start',
                             'journalize', 'unjournalize', 'force_balance', 'reverse_entry'})


def _process_note(ctx, result) -> None:
    """Every command leaves a line in the record's comments.process (Bill, 2026-11-30: "we need
    to add a comment.process on verbs"): model~verb, who, when. A command may say more by
    returning ``process_note`` in its result. The log has the detail; this is what a person
    reading the record sees."""
    obj = ctx.obj
    if obj is None or obj.pk is None or ctx.verb in NO_PROCESS_NOTE or not hasattr(obj, 'comments'):
        return
    from apps.core.services.comment_stamp import append_comment
    text = (result.pop('process_note', None) if isinstance(result, dict) else None) or f'{ctx.model_key}~{ctx.verb}'
    if append_comment(obj, 'process', str(text)[:400], user=getattr(ctx.actor, 'user', None),
                      source=f'{ctx.model_key}~{ctx.verb}'):
        type(obj).objects.filter(pk=obj.pk).update(comments=obj.comments)


def _command_record(actor: Actor, verb: str, model_key: str, record_id, admitted: bool = False,
                    unseen: bool = False):
    """The record, locked: one the actor sees, and (unless this command admits them) one their role
    changes. ``admitted`` and ``unseen`` are what register_command says of ``admit`` and ``unseen``."""
    from apps.core.services.door import resolve_model
    model_cls, model_key, _norm = resolve_model(model_key)
    if record_id is None:
        raise Refused(400, 'record_required', f'Name the {model_key}: /wcapi/{model_key}/<id>/.')
    if actor.is_guarded and not unseen:
        from apps.core.services.record_serialize import unseen, visible_queryset
        if not visible_queryset(model_key, actor=actor)[1].filter(pk=record_id).exists():
            raise unseen(actor, model_key, record_id)
    if actor.is_guarded and not admitted:
        from apps.core.services.role_filter import edit_refusal, get_user_filter_config
        if not (get_user_filter_config(actor, model_key) or {}).get('edit'):
            raise Refused(403, 'edit_not_permitted',
                          f'Your role may not change {model_key} records. Ask someone whose role does.', model_key)
        # The edit scope holds for a command as for a save: wide visibility, narrow edit.
        refusal = edit_refusal(actor, model_key, model_cls(pk=record_id), verb)
        if refusal:
            raise Refused(403, *refusal, model_key)
    obj = model_cls.objects.select_for_update().filter(pk=record_id).first()
    if obj is None:
        raise Refused(404, 'not_found', 'Record not found', 'Record not found')
    return obj

#: REST names the verb with the HTTP method (Bill, 2026-09-24: REST only). A command is
#: the last segment of POST /wcapi/<model>/<id>/<command>/.
METHOD_VERBS = {'GET': 'get', 'POST': 'new', 'PUT': 'save', 'PATCH': 'save',
                'DELETE': 'delete'}


@acts
def run(actor: Actor, verb: str, model_key: str, payload: dict):
    """Every channel's way in: an actor, a verb, a model, a payload."""
    base = VERBS.get(verb)
    if base is None:
        raise Refused(404, 'unknown_verb', f'{verb} is not a verb.', {'verbs': sorted(VERBS)})
    return base(actor, model_key, dict(payload or {}))


# ── the hooks around every base ───────────────────────────────────────

#: How many user hooks are running, one inside another. A user hook may write a record
#: (create_action); that record's code hooks run, and so does its own user hook — once.
#: A third level is refused, so a hook cannot feed itself (Fable review, 2026-09-24).
_USER_HOOK_DEPTH = contextvars.ContextVar('wc_user_hook_depth', default=0)
MAX_USER_HOOK_DEPTH = 2


def before(ctx: HookContext) -> None:
    """Code, then user. Either may refuse with ``Refused``."""
    behaviour_for(ctx.model_key).hook('before', ctx)
    _user_hook(ctx, 'pre')
    cost_log.before(ctx)            # an agent's cost is read before the verb and logged after it
    cost_by_hand.before(ctx)        # an item's cost, before a login's save of it (Q908)


def after(ctx: HookContext) -> None:
    """Code, then user — only ever called after the base succeeded.

    An after hook that fails does not undo the base (Bill, 2026-09-24): the save stands,
    what the failing hook wrote is rolled back to its own savepoint, and the admins get a
    critical action that stays open until the hook is fixed.
    """
    cost_log.after(ctx)             # not a hook: a cost that cannot be logged fails the verb
    cost_by_hand.after(ctx)         # nor is this: a cost changed by hand leaves its comment and its Log, or is not changed
    layers = (('code', lambda: behaviour_for(ctx.model_key).hook('after', ctx)),
              ('user', lambda: _user_hook(ctx, 'post')))
    for layer, run in layers:
        try:
            with transaction.atomic():
                run()
        except UserHookFailed as failed:
            _rolled_back(ctx)
            _after_hook_failed(ctx, layer, failed.note)
        except Exception as exc:  # noqa: BLE001 — reported loudly below, never swallowed
            _rolled_back(ctx)
            _after_hook_failed(ctx, layer, f'{type(exc).__name__}: {exc}')


def _rolled_back(ctx: HookContext) -> None:
    """The savepoint undid the hook's writes; the instance forgets them too, so nothing
    after it (the keyword save, the next layer) writes them back."""
    pk = getattr(ctx.obj, 'pk', None)
    if pk is not None and type(ctx.obj).objects.filter(pk=pk).exists():
        ctx.obj.refresh_from_db()


class UserHookFailed(Exception):
    """A user after hook recorded problems instead of raising. Raised inside the hook's
    savepoint so what the hook did write — a set, a created action, a log line — is rolled
    back with it, as a code hook's writes are (Fable review of step 1, 2026-09-24)."""

    def __init__(self, note: str):
        super().__init__(note)
        self.note = note


def _user_hook(ctx: HookContext, moment: str) -> None:
    from apps.core.services.report_hooks import (HookBlocked, HookSlotConflict,
                                                 hooks_for_point, run_hooks, slot_point)
    depth = _USER_HOOK_DEPTH.get()
    if depth >= MAX_USER_HOOK_DEPTH:
        point = slot_point(ctx.model_key, ctx.verb, moment)
        if hooks_for_point(point):
            raise Refused(409, 'hook_depth',
                          f'A hook wrote a {ctx.model_key} whose own hook would write again '
                          f'({point}). Hooks may nest {MAX_USER_HOOK_DEPTH} deep.',
                          {'point': point})
        return

    token = _USER_HOOK_DEPTH.set(depth + 1)
    try:
        result = run_hooks(ctx.model_key, ctx.verb, moment, ctx.obj, changed=set(ctx.changed),
                           user=ctx.user)
    except HookBlocked as blocked:
        raise Refused(400, 'hook_blocked', blocked.message, blocked.message,
                      extra={'report': blocked.report_ida})
    except HookSlotConflict as conflict:
        raise Refused(409, 'hook_slot_conflict', str(conflict),
                      {'point': conflict.point, 'reports': conflict.idas})
    finally:
        _USER_HOOK_DEPTH.reset(token)

    if result.errors:
        note = '; '.join(result.errors)
        console_logger.warning('[HOOK] %s.%s_%s problems: %s', ctx.model_key, ctx.verb,
                               moment, note)
        if moment == 'post':
            raise UserHookFailed(note)
    if moment == 'post' and result.set_fields and ctx.verb == 'save':
        _save_hook_fields(ctx.obj, result.set_fields)


def _save_hook_fields(obj, paths) -> None:
    """What a post rule set is written once, as the fields it touched — not a second full
    save outside the door."""
    fields = {str(p).split('.', 1)[0] for p in paths}
    names = {f.name for f in obj._meta.concrete_fields}
    update = sorted(fields & names)
    if not update:
        return
    update += [f for f in ('version', 'dt_modified') if f in names and f not in update]
    obj.save(update_fields=update)


# ── an after hook that failed ─────────────────────────────────────────

#: Set while the fault action is being written, so a failure in the action's own hooks
#: is logged rather than opening another fault action about itself.
_REPORTING_FAULT = contextvars.ContextVar('wc_reporting_hook_fault', default=False)


def _after_hook_failed(ctx: HookContext, layer: str, error: str) -> None:
    from apps.core.services.report_hooks import slot_point
    point = slot_point(ctx.model_key, ctx.verb, 'post')
    message = f'{layer} after hook at {point} failed: {error}'
    console_logger.error('[HOOK] %s (record %s — the %s stands)', message,
                         getattr(ctx.obj, 'pk', None), ctx.verb)
    ctx.messages.append(message)
    if _REPORTING_FAULT.get():
        return
    token = _REPORTING_FAULT.set(True)
    try:
        with transaction.atomic():
            _open_fault_action(ctx, point, layer, message)
    except Exception:  # noqa: BLE001 — the log line above is the record of last resort
        console_logger.exception('[HOOK] could not open the fault action for %s', point)
    finally:
        _REPORTING_FAULT.reset(token)


def admins_to_tell():
    """The people an admin action is for (Q664: "the admins"): active contacts whose role is
    admin, and active superusers, the first five. Never an agent login, whatever flag it
    carries: an agent ticked superuser on an older install (S2-017) is not a person who runs
    the installation, and the action may be about what that very login did."""
    from django.db.models import Q
    from apps.core.models import Contact
    return list(Contact.objects.filter(Q(role='admin') | Q(is_superuser=True), is_active=True)
                .exclude(role='agent').order_by('pk')[:5])


def open_admin_action(*, source: str, title: str, description: str, priority: int, refs: dict) -> int:
    """Open an Action for the admins to act on, written by the system through the save door: the
    one way the server raises something to the people who run the installation (a failing after
    hook; costs set by an agent, services/cost_log.py). Returns the action's id.

    With no admin to give it to, the Action is still opened, assigned to no one, and that is
    said where it will be found: an error in the server log and a row in the Log (purpose
    audit, action no_admin_to_tell) naming the Action."""
    from apps.core.services.save import save_record
    admins = [{'id': c.pk} for c in admins_to_tell()]
    action_id = save_record(Actor.system(source=source), {
        'action': {'en': title},
        'description': {'en': description},
        'priority': priority,
        'kanban_column': 'Backlog',
        'assigned_to': admins,
        'refs': refs,
    }, model_key='action').obj_id
    if not admins:
        from apps.core.models.log import Log
        console_logger.error('[ADMIN ACTION] action %s (%s) has no one to go to: no active contact has '
                             'role admin and no active superuser is a person. Title: %s', action_id, source, title)
        Log.write('audit', 'no_admin_to_tell', model_name='action', record_id=action_id,
                  name=f'Action {action_id} is assigned to no one: no active admin or superuser to tell',
                  details={'source': source, 'title': title,
                           'fix': 'Give a person the role admin (or tick superuser), then assign this action.'})
    return action_id


def open_admin_actions(**marked):
    """The Actions carrying this mark that the admins still have to work: active, not in the
    Complete column, and their status neither complete nor canceled. The one test of "open" for
    an Action the server raises to the admins and reuses while it stands (a failing hook's, the
    cost log's): one that an admin completed, canceled or deactivated is done with, and the next
    event raises a new one (final review 4: a canceled one stayed "open" for ever, in the Backlog
    column, and every later cost was told to no one)."""
    from apps.core.models import Action
    from apps.core.services import access
    return (Action.objects.filter(is_active=True, **marked).exclude(kanban_column='Complete')
            .exclude(status__in=access.PORTAL_CLOSED_ACTION_STATUSES))


def _open_fault_action(ctx: HookContext, point: str, layer: str, message: str) -> None:
    """One open critical action per failing hook, assigned to the admins, until it is fixed.
    A repeat failure while it is open adds nothing — the action already says so."""
    key = f'{point}:{layer}'
    if open_admin_actions(refs__hook_fault__key=key).exists():
        return
    open_admin_action(
        source='hook',
        title=f'Fix the {layer} after hook at {point}',
        description=(f'{message}\n\nThe {ctx.verb} of {ctx.model_key} '
                     f'#{getattr(ctx.obj, "pk", None)} was kept. This action stays '
                     f'open until the hook is fixed.'),
        priority=1,                         # the highest
        refs={'hook_fault': {'key': key, 'point': point, 'layer': layer,
                             'record_id': getattr(ctx.obj, 'pk', None)}})
