"""
Status Guard — Transition Validation for Transactions
=====================================================

Single source of truth for:
1. Which status transitions are allowed per transaction type
2. Pre-conditions that must be met before a transition
3. Journalized record protection — no modifications after GL posting

Over-the-counter invoices are a first-class path. Invoice can exist
standalone with no parent order. Guard rails enforce data integrity,
not business process assumptions.

Decision: 2026-08-06. Review due: 2026-11-06.
"""
from __future__ import annotations

from typing import Optional

from django.apps import apps as dj_apps
from django.db.models import Q

from apps.transactions.services.journal_blocks import NO_JOURNAL, PLANNED, tally
from apps.transactions.services.validate_transaction import ValidationResult
from apps.core.services.door import Actor
from apps.core.services.save import save_record


# ─────────────────────────────────────────────────────────────────────────────
# Allowed transitions per transaction type
# ─────────────────────────────────────────────────────────────────────────────

# Terminal statuses — no transitions out
TERMINAL = {'complete', 'canceled', 'paid', 'void'}

#: A document in one of these no longer stands: it is not counted, and it holds up nothing. The one list,
#: spelled as the shipped status lists spell it (L2a-002: "void" here was "voided" there).
GONE = ('void', 'delete', 'canceled')

#: A document ends in one of two ways, and these are the words for each, as a person or an import may spell them.
#: NEGATING: it did not happen. Refused once it is journalized (Bill, Q849; reversal.py). Until then the document gives back
#: what it did and is worth nothing (ended.py). One that ended is not journalized (journal_blocks), and goods are not received
#: for a purchase or workorder at one.
NEGATING = frozenset({*GONE, 'cancelled', 'voided', 'deleted', 'rejected', 'declined'})
#: COMPLETING: it finished normally, and it still stands. Allowed on a purchase, receipt or workorder with its goods in.
#: FINISHED: of those, the words that say the work was done. A workorder at one carries nothing in WIP any more: what is
#: left there posts as its cost variance (Bill, Q874: closed and completed as well as complete; accounts/services/journalize.py).
FINISHED = frozenset({'complete', 'completed', 'closed'})
COMPLETING = frozenset({*FINISHED, 'archived', 'expired', 'inactive'})
#: The figures of open documents ask _CLOSED below, where a word no shipped list has is an ordinary one (Bill, Q831).

#: The special statuses that end a document. One in any other status is open: blank, new, planned, on-hold, a word
#: of the company's own (Bill, Q831: "Only special values such as "no-journal" should exclude them"). Every figure
#: and work flow of open documents asks this, through closed_statuses() or open_documents(); none lists the
#: ordinary words it lets in.
_CLOSED = frozenset({*TERMINAL, *GONE, 'closed', 'rejected'})
#: What ends one kind only: its lines went on to other documents, or its offer ran out.
_CLOSED_ALSO = {'quote': frozenset({'converted', 'expired'}), 'order': frozenset({'converted', 'split'})}
#: A hand lock puts this word in status and keeps the document's own (document_lock); that one is judged.
_LOCKED = 'locked'


#: The list's own word for them: /order?open_documents=true. A screen asks it, and holds no rule of its own (Bill, Q833).
OPEN_WORD = 'open_documents'


def closed_statuses(model_type: str) -> frozenset:
    """The special statuses that end a document of this kind."""
    return _CLOSED | _CLOSED_ALSO.get(model_type, frozenset())


def word(status) -> str:
    return str(status or '').strip().lower()


def own_word(document) -> str:
    """The document's own status: one locked by hand has the word it had before the lock."""
    said = word(document.status)
    if said != _LOCKED:
        return said
    health = (document.metadata or {}).get('health') or {}
    return word((health.get('lock') or {}).get('status_before'))


def _without(statuses) -> Q:
    """The documents whose status is none of these, however it is spelled; one locked by hand is judged by the status
    it had before."""
    pattern = r'^\s*(' + '|'.join(sorted(statuses)) + r')\s*$'
    own, before = 'status', 'metadata__health__lock__status_before'
    ended = Q(**{f'{own}__isnull': False, f'{own}__iregex': pattern})
    locked = Q(**{f'{own}__isnull': False, f'{own}__iregex': rf'^\s*{_LOCKED}\s*$',
                  f'{before}__isnull': False, f'{before}__iregex': pattern})
    return ~ended & ~locked


def open_documents(model_type: str) -> Q:
    """The open documents of a kind, for a figure or a list of them."""
    return _without(closed_statuses(model_type))


def standing_documents() -> Q:
    """The documents that stand, finished ones too: what was sold, for a figure of sales."""
    return _without(GONE)


#: 'new' is what a document is born with (core/services/defaults.SHIPPED_STATUS; Bill,
#: 2026-12-10): it leaves for 'planned' or for anything 'planned' may.
TRANSITIONS = {
    'quote': {
        'new':              ['planned', 'signoff-request', 'released', 'canceled'],
        'planned':          ['signoff-request', 'released', 'canceled'],
        'signoff-request':  ['released', 'planned', 'canceled'],
        'released':         ['sent', 'in-progress', 'on-hold', 'canceled'],
        'sent':             ['accepted', 'rejected', 'on-hold', 'canceled'],
        'accepted':         ['converted', 'on-hold', 'canceled'],
        'rejected':         [],
        'converted':        [],
        'in-progress':      ['complete', 'on-hold', 'canceled'],
        'on-hold':             ['released', 'sent', 'in-progress', 'canceled'],
        'complete':         [],
        'canceled':         [],
    },
    'order': {
        'new':              ['planned', 'signoff-request', 'released', 'canceled'],
        'planned':          ['signoff-request', 'released', 'canceled'],
        'signoff-request':  ['released', 'planned', 'canceled'],
        'released':         ['in-progress', 'on-hold', 'canceled'],
        'in-progress':      ['complete', 'on-hold', 'canceled'],
        'on-hold':             ['released', 'in-progress', 'canceled'],
        'complete':         [],
        'canceled':         [],
    },
    'invoice': {
        'new':              ['planned', 'signoff-request', 'released', 'canceled'],
        'planned':          ['signoff-request', 'released', 'canceled'],
        'signoff-request':  ['released', 'planned', 'canceled'],
        'released':         ['in-progress', 'on-hold', 'canceled'],
        'in-progress':      ['complete', 'on-hold', 'canceled'],
        'on-hold':             ['released', 'in-progress', 'canceled'],
        'complete':         [],
        'canceled':         [],
    },
    'purchase': {
        'new':              ['planned', 'signoff-request', 'released', 'canceled'],
        'planned':          ['signoff-request', 'released', 'canceled'],
        'signoff-request':  ['released', 'planned', 'canceled'],
        'released':         ['in-progress', 'on-hold', 'canceled'],
        'in-progress':      ['complete', 'on-hold', 'canceled'],
        'on-hold':             ['released', 'in-progress', 'canceled'],
        'complete':         [],
        'canceled':         [],
    },
    'workorder': {
        'new':              ['planned', 'signoff-request', 'released', 'canceled'],
        'planned':          ['signoff-request', 'released', 'canceled'],
        'signoff-request':  ['released', 'planned', 'canceled'],
        'released':         ['in-progress', 'on-hold', 'canceled'],
        'in-progress':      ['complete', 'on-hold', 'canceled'],
        'on-hold':             ['released', 'in-progress', 'canceled'],
        'complete':         [],
        'canceled':         [],
    },
    'requisition': {
        'new':              ['planned', 'signoff-request', 'released', 'canceled'],
        'planned':          ['signoff-request', 'released', 'canceled'],
        'signoff-request':  ['released', 'planned', 'canceled'],
        'released':         ['in-progress', 'on-hold', 'canceled'],
        'in-progress':      ['complete', 'on-hold', 'canceled'],
        'on-hold':             ['released', 'in-progress', 'canceled'],
        'complete':         [],
        'canceled':         [],
    },
    'cash': {
        'new':              ['planned', 'released', 'canceled'],
        'planned':          ['released', 'canceled'],
        'released':         ['complete', 'canceled'],
        'complete':         [],
        'canceled':         [],
        'void':             [],
    },
}
#: A document that is journalized may be held out of the GL from any open status, and let go again.
for _kind in ('invoice', 'workorder', 'cash'):
    for _next in TRANSITIONS[_kind].values():
        if _next:
            _next.append(NO_JOURNAL)
    TRANSITIONS[_kind][NO_JOURNAL] = [s for s in ('planned', 'released', 'in-progress', 'complete', 'canceled')
                                      if s in TRANSITIONS[_kind]]



# ─────────────────────────────────────────────────────────────────────────────
# Journalized record protection
# ─────────────────────────────────────────────────────────────────────────────

# Models where journalization locks the record from modification
JOURNALIZABLE_MODELS = {
    'invoice', 'cash', 'purchase',
    'invoice_line', 'purchase_line', 'receipt_line',
}

#: Bill, 2026-09-26: a journalized record is corrected by an amending document, so the fault
#: stays glaring and can later be prevented. Unjournalizing stays possible, and loud.
AMEND_COACHING = ("Correct it with an amending document: a return "
                  "(negative) line or credit, an adjustment invoice, or an inventory adjustment (a count workorder). "
                  "(Unjournalize is POST /wcapi/<model>/<id>/unjournalize/ with a reason, and it "
                  "is counted.)")


def is_journalized(instance) -> bool:
    """Check if a record has been journalized (GL posted).

    Journalized records are identified by dt_journaled != 0.
    For line models, check the parent header.
    """
    # Direct check — dt_journaled non-zero means locked
    dt_j = getattr(instance, 'dt_journaled', 0) or 0
    if dt_j != 0:
        return True

    # For line models, check the parent header
    model_name = instance.__class__.__name__.lower()
    parent_field = None
    if model_name == 'invoiceline':
        parent_field = 'invoice'
    elif model_name == 'purchaseline':
        parent_field = 'purchase'
    elif model_name == 'receiptline':
        parent_field = 'receipt'

    if parent_field:
        parent = getattr(instance, parent_field, None)
        if parent:
            parent_dt_j = getattr(parent, 'dt_journaled', 0) or 0
            if parent_dt_j != 0:
                return True

    # Commission check — if this record's commission has been accrued
    commission = getattr(instance, 'commission', None) or {}
    if commission.get('accrued'):
        return True

    return False


# ─────────────────────────────────────────────────────────────────────────────
# Pre-condition checks
# ─────────────────────────────────────────────────────────────────────────────

def _stored_lines(instance, model_type: str):
    """The stored lines of a document, or None for a model that has none."""
    line_model_map = {
        'quote': ('transactions', 'QuoteLine', 'quote_id'),
        'order': ('transactions', 'OrderLine', 'order_id'),
        'invoice': ('transactions', 'InvoiceLine', 'invoice_id'),
        'purchase': ('transactions', 'PurchaseLine', 'purchase_id'),
        'receipt': ('transactions', 'ReceiptLine', 'receipt_id'),
        'workorder': ('transactions', 'WorkOrderLine', 'workorder_id'),
        'requisition': ('transactions', 'RequisitionLine', 'requisition_id'),
    }
    entry = line_model_map.get(model_type)
    if not entry:
        return None
    app, model_name, fk_field = entry
    return dj_apps.get_model(app, model_name).objects.filter(**{fk_field: instance.pk})


def _has_applied_cash_entries(instance) -> bool:
    """Check if a transaction has cash applied."""
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    model_name = instance.__class__.__name__.lower()
    return GlJournal.objects.filter(
        source_id=instance.pk, source_model=model_name
    ).exists()


#: What a document must have before a money step — release, convert (invoice), journalize —
#: may take it (the team, 2026-11-06; Bill: save stays permissive, a template order without a
#: customer saves). A quote, order or invoice names a customer and terms; a purchase or receipt a
#: vendor and terms; every document at least one line. A workorder builds and a requisition
#: wants: lines only. The hard requirement lives on the state change, not on save.
REQUIRES = {
    'quote': ('customer', 'terms', 'lines'), 'order': ('customer', 'terms', 'lines'),
    'invoice': ('customer', 'terms', 'lines'),
    'purchase': ('vendor', 'terms', 'lines'), 'receipt': ('vendor', 'terms', 'lines'),
    'workorder': ('lines',), 'requisition': ('lines',),
}
#: What a convert needs of its source, by target. Invoicing is a money step: the source carries the
#: customer and terms the invoice bills on. Receiving is goods arriving: a vendor and lines; the terms
#: bind at the bill, not at the dock (the lead, 2026-11-06). Other converts are planning steps and free.
CONVERT_REQUIRES = {'invoice': ('customer', 'terms', 'lines'), 'receipt': ('vendor', 'lines')}
#: Posting releases a document that is not released yet, a planned one among them, in the same act, and says so
#: (Bill, 2026-11-08: "we can guide but not create barriers"; Q826): once posted no status moves (validate_transition), so one posted as it
#: is would freeze there; wc_demo held eleven such invoices on 2026-11-07, at planned, open, active and pending.
#: A blank status is one of these: it never blocks (Bill, Q823). What does block is journal_blocks.BLOCKS.
#: A receipt releases when it receives (behaviours.release_when_received); one posted before any line received
#: releases here (Bill, 2026-11-26). A workorder releases too (Q832).
_NOT_YET = ('', 'new', PLANNED, 'draft')
RELEASES_ON_POST = {'invoice': (*_NOT_YET, 'open', 'active', 'pending'), 'receipt': _NOT_YET,
                    'cash': (PLANNED,), 'workorder': _NOT_YET}
_LINE_MODELS = {'quote': 'QuoteLine', 'order': 'OrderLine', 'invoice': 'InvoiceLine', 'purchase': 'PurchaseLine',
                'receipt': 'ReceiptLine', 'workorder': 'WorkOrderLine', 'requisition': 'RequisitionLine'}


def _lines_left(instance, model_type: str, gone) -> int:
    """How many stored lines are left once ``gone`` (payload lines, named by id or uuid) are deleted."""
    lines = _stored_lines(instance, model_type)
    if lines is None:
        return 0
    named = {str(l.get(key)) for l in gone for key in ('id', 'uuid') if l.get(key)}
    return sum(1 for pk, uuid in lines.values_list('pk', 'uuid') if not {str(pk), str(uuid)} & named)


def incomplete(instance, model_type: str, payload_lines=None, needs=None) -> list[str]:
    """The requirements ``instance`` lacks, by name (customer, vendor, terms, line); [] when it
    is complete. ``needs`` is the step's tuple (REQUIRES[model_type] when None). ``payload_lines``
    are the lines of the same save, written after the hooks: what counts is the lines the document
    will have when it is done, the stored ones less those it deletes, and the new ones."""
    missing = []
    for need in (REQUIRES.get(model_type, ()) if needs is None else needs):
        if need == 'lines':
            sent = [l for l in (payload_lines or []) if isinstance(l, dict)]
            gone = [l for l in sent if l.get('_removed') or l.get('_delete')]
            if (len(gone) == len(sent) and not _lines_left(instance, model_type, gone)
                    and not _holds_its_own_stock(instance, model_type)):
                missing.append('line')
        elif need == 'terms':
            if not (getattr(instance, 'terms', None) or '').strip():
                missing.append('terms')
        elif not getattr(instance, f'{need}_id', None):
            missing.append(need)
    return missing


def _holds_its_own_stock(instance, model_type: str) -> bool:
    """An opening workorder (restate_gl_by_layer) has no lines: the opening layers' movements name the
    workorder itself, and they are what it posts. Without this it could be unjournalized and never
    journalized again."""
    return model_type == 'workorder' and dj_apps.get_model('products', 'InventoryMovement').objects.filter(
        parent_model='workorder', parent_id=instance.pk).exists()


def releases_on_post(instance, model_type: str) -> bool:
    """Whether posting ``instance`` releases it in the same act (RELEASES_ON_POST)."""
    return (getattr(instance, 'status', '') or '').strip().lower() in RELEASES_ON_POST.get(model_type, ())


def release_on_post_note(model_type: str, status: str) -> str:
    return f"Posting releases this {status or 'blank'} {model_type} in the same act."


def planned_in(rows, model_type: str) -> dict:
    """How many of a queryset are planned, and what posting does to them: {count, message}. For information; a
    planned document is not held (Q826)."""
    count = tally(rows, (PLANNED,))[PLANNED]
    name = 'cash record' if model_type == 'cash' else model_type
    if not count:
        return {'count': 0, 'message': f'No {name} is planned.'}
    who = f"{count} planned {name}{'' if count == 1 else 's'}"
    return {'count': count, 'message': f'{who} will be released by posting.'}


def _article(word: str) -> str:
    return 'An' if word[:1].lower() in 'aeiou' else 'A'


def incomplete_coaching(model_type: str, step: str, missing: list, needs=None) -> str:
    needs = ', '.join(w if w != 'line' else 'at least one line'
                      for w in (REQUIRES.get(model_type, ()) if needs is None else needs))
    lacks = ', '.join(f'no {w}' for w in missing)
    return (f'{_article(model_type)} {model_type} cannot {step} without {needs}. This one has {lacks}. '
            f'Save it as it is; add what it lacks, then {step} again.')


def _check_preconditions(instance, model_type: str, from_status: str, to_status: str) -> list[str]:
    """Check pre-conditions for a specific transition. Returns list of error messages."""
    errors = []

    # ── Released requires the document to be complete (REQUIRES) ──
    if to_status == 'released':
        missing = incomplete(instance, model_type)
        if missing:
            errors.append(incomplete_coaching(model_type, 'release', missing))

    # ── Cancel blocked if cash_entries applied ──
    if to_status == 'canceled':
        if _has_applied_cash_entries(instance):
            errors.append(f"Cannot cancel — has journalized GL entries. Void or credit instead.")

    # ── Order complete requires all lines shipped ──
    if model_type == 'order' and to_status == 'complete':
        try:
            OrderLine = dj_apps.get_model('transactions', 'OrderLine')
            lines = OrderLine.objects.filter(order_id=instance.pk)
            for line in lines:
                qty = line.quantity or {}
                ordered = qty.get('ordered', 0) or 0
                shipped = qty.get('shipped', 0) or 0
                if shipped < ordered:
                    errors.append("Cannot complete order — not all lines are shipped")
                    break
        except Exception:
            pass

    return errors


# ─────────────────────────────────────────────────────────────────────────────
# Main validation entry point
# ─────────────────────────────────────────────────────────────────────────────

#: Under way, though no lifecycle lists it: not brought back to a start.
_UNDER_WAY = frozenset({'partial'})


def _moves_from(model_type: str, status) -> tuple:
    """The statuses a document may go to from this one. A status the lifecycle does not list is an ordinary one, blank
    or a word of the company's own, and moves as a new document does (Bill, Q823, Q831); one that ended the
    document, or says it is under way, goes nowhere."""
    lifecycle, status = TRANSITIONS.get(model_type, {}), word(status)
    if status not in lifecycle and status not in closed_statuses(model_type) | _UNDER_WAY:
        status = 'new'
    return tuple(lifecycle.get(status, ()))


def may_move(model_type: str, from_status: str, to_status: str) -> bool:
    """Whether the lifecycle lets a document go from one status to the other (TRANSITIONS); staying
    where it is moves nothing."""
    return from_status == to_status or to_status in _moves_from(model_type, from_status)


def validate_transition(
    instance,
    model_type: str,
    to_status: str,
) -> ValidationResult:
    """Validate a status transition for a transaction.

    Called from wcapi save (when status field changes) and from
    transition action views.

    Args:
        instance: The transaction model instance (current state)
        model_type: 'order', 'invoice', 'quote', 'purchase',
                    'workorder', 'requisition', 'cash'
        to_status: The requested new status

    Returns:
        ValidationResult with can_proceed, errors, warnings
    """
    errors = []
    warnings = []
    from_status = getattr(instance, 'status', '') or ''

    # ── Journalized lock — no status changes on posted records ──
    if is_journalized(instance):
        return ValidationResult(
            False,
            [f"Cannot change status — {model_type} has been journalized. {AMEND_COACHING}"],
        )

    # ── Same status — no-op, allow ──
    if from_status == to_status:
        return ValidationResult(True)

    # ── Check transition is allowed ──
    allowed = _moves_from(model_type, from_status)

    if not may_move(model_type, from_status, to_status):
        if from_status in TERMINAL:
            errors.append(f"Cannot transition from terminal status '{from_status}'")
        else:
            errors.append(
                f"Cannot transition {model_type} from '{from_status}' to '{to_status}'. "
                f"Allowed: {', '.join(allowed) if allowed else '(none — terminal status)'}"
            )
        return ValidationResult(False, errors)

    # ── Approval gate — check if transition requires signoff ──
    approval_result = check_approval_required(instance, model_type, from_status, to_status)
    if approval_result.get('required') and from_status != 'signoff-request':
        # Redirect to signoff-request instead of target status
        warnings.append(
            f"Approval required: {approval_result.get('rule_name', 'approval rule')}. "
            f"Status set to signoff-request pending approval."
        )
        return ValidationResult(
            True, errors, warnings,
            redirect_status='signoff-request',
            approval=approval_result,
        )

    # ── Signoff_request → released: verify all approvals complete ──
    if from_status == 'signoff-request' and to_status not in ('planned', 'canceled'):
        config = getattr(instance, 'config', None) or {}
        signoff = config.get('signoff', {})
        if signoff.get('required') and signoff.get('status') != 'approved':
            errors.append("Cannot proceed — pending approvals not yet complete")
            return ValidationResult(False, errors)

    # ── Check pre-conditions ──
    precondition_errors = _check_preconditions(instance, model_type, from_status, to_status)
    errors.extend(precondition_errors)

    can_proceed = len(errors) == 0
    return ValidationResult(can_proceed, errors, warnings)


def validate_modification(
    instance,
    model_type: str,
    changed_fields: Optional[set] = None,
) -> ValidationResult:
    """Validate that a record can be modified at all.

    Called from wcapi save before field-level changes are applied.
    Blocks all edits on journalized records (except status transitions,
    which go through validate_transition).

    Args:
        instance: The model instance
        model_type: Model type key
        changed_fields: Set of field names being changed (optional)

    Returns:
        ValidationResult — False if record is locked by journalization
    """
    # Normalize model_type for line models
    check_type = model_type.replace('_line', '').replace('line', '')

    if model_type in JOURNALIZABLE_MODELS or check_type in JOURNALIZABLE_MODELS:
        if is_journalized(instance):
            return ValidationResult(False, [f"Cannot modify {model_type}. {AMEND_COACHING}"])

    return ValidationResult(True)


# ─────────────────────────────────────────────────────────────────────────────
# Approval gate — Setting-driven signoff rules
# ─────────────────────────────────────────────────────────────────────────────

def _get_approval_rules(model_type: str) -> list:
    """Load approval rules from Setting config.approval for a transaction type.

    Setting purpose: 'wc:approval', parent_model: model_type (e.g. 'purchase').
    Falls back to 'wc:approval' with parent_model='transaction' for shared rules.
    """
    Setting = dj_apps.get_model('core', 'Setting')
    rules = []

    for parent in (model_type, 'transaction'):
        setting = Setting.objects.filter(
            purpose='wc:approval', parent_model=parent, is_active=True,
        ).first()
        if setting and isinstance(setting.config, dict):
            config_rules = setting.config.get('approval', {}).get('rules', [])
            if isinstance(config_rules, list):
                rules.extend(config_rules)

    return rules


def _evaluate_condition(instance, condition: dict) -> bool:
    """Evaluate a simple condition against a transaction instance.

    Condition format: {"field": "totals.total", "op": ">=", "value": 5000}
    Supports dotted field paths into JSON envelopes.
    """
    if not condition:
        return True  # No condition = always applies

    field_path = condition.get('field', '')
    op = condition.get('op', '>=')
    threshold = condition.get('value', 0)

    # Resolve dotted path (e.g., "totals.total")
    parts = field_path.split('.')
    val = instance
    for part in parts:
        if isinstance(val, dict):
            val = val.get(part)
        else:
            val = getattr(val, part, None)
        if val is None:
            return False

    try:
        val = float(val)
        threshold = float(threshold)
    except (TypeError, ValueError):
        return False

    if op == '>=':
        return val >= threshold
    elif op == '>':
        return val > threshold
    elif op == '<=':
        return val <= threshold
    elif op == '<':
        return val < threshold
    elif op == '==':
        return val == threshold
    elif op == '!=':
        return val != threshold
    return False


def check_approval_required(instance, model_type: str, from_status: str, to_status: str) -> dict:
    """Check if a status transition requires approval.

    Returns:
        {'required': False} if no approval needed.
        {'required': True, 'rule_name': str, 'assigned_to': [...]} if approval needed.
    """
    rules = _get_approval_rules(model_type)

    for rule in rules:
        if not isinstance(rule, dict):
            continue

        # Check trigger matches
        if rule.get('trigger') != 'status_change':
            continue
        if rule.get('from', '') and rule['from'] != from_status:
            continue
        if rule.get('to', '') and rule['to'] != to_status:
            continue

        # Check condition
        condition = rule.get('condition')
        if condition and not _evaluate_condition(instance, condition):
            continue

        # Rule matches — approval required
        return {
            'required': True,
            'rule_name': rule.get('name', 'Approval required'),
            'assigned_to': rule.get('assigned_to', []),
            'blocked_transition': {'from': from_status, 'to': to_status},
        }

    return {'required': False}


def create_signoff_action(instance, model_type: str, approval: dict) -> Optional[int]:
    """Create an Action record for signoff approval.

    Populates transaction config.signoff with the approval state.
    Returns the Action ID or None.
    """
    import time
    Action = dj_apps.get_model('core', 'Action')

    from datetime import datetime, timezone as tz

    assigned_to = approval.get('assigned_to', [])
    blocked_transition = approval.get('blocked_transition', {})
    rule_name = approval.get('rule_name', 'Approval required')

    # Stamp dt_requested on active assignees (measures administrative drag)
    now_iso = datetime.now(tz.utc).isoformat()
    for entry in assigned_to:
        if entry.get('status') == 'active':
            entry['dt_requested'] = now_iso
            entry['dt_response'] = ''

    # Create the Action
    action = save_record(Actor.system(source='signoff'), dict(
        action={'en': f'SignOff Request: {rule_name}'},
        description={'en': f'{model_type.title()} #{instance.ida} requires approval to transition '
                     f'from {blocked_transition.get("from", "?")} to {blocked_transition.get("to", "?")}. '
                     f'Rule: {rule_name}'},
        assigned_to=assigned_to,
        kanban_column='Backlog',
        action_type='follow-up',
        priority=2,
        status='open',
    ), model_key='action').obj

    # Write signoff state into transaction config
    config = getattr(instance, 'config', None) or {}
    if not isinstance(config, dict):
        config = {}

    config['signoff'] = {
        'required': True,
        'action_id': action.id,
        'rule_name': rule_name,
        'blocked_transition': blocked_transition,
        'assigned_to': assigned_to,
        'approvals': [],
        'status': 'pending',
    }

    type(instance).objects.filter(pk=instance.pk).update(config=config)

    return action.id


def record_signoff(instance, contact_id: int, contact_name: str, status: str = 'approved') -> dict:
    """Record an individual's signoff on a transaction.

    When all sequential approvers have signed off, config.signoff.status
    changes to 'approved' and the blocked transition can proceed.

    Args:
        instance: transaction instance
        contact_id: who is signing off
        contact_name: display name
        status: 'approved' or 'rejected'

    Returns:
        {'signoff_status': 'pending'|'approved'|'rejected', 'next_sequence': int|None}
    """
    import time
    from datetime import datetime, timezone

    config = getattr(instance, 'config', None) or {}
    signoff = config.get('signoff', {})

    if not signoff.get('required'):
        return {'error': 'No signoff required on this record'}

    approvals = signoff.get('approvals', [])
    assigned_to = signoff.get('assigned_to', [])

    now_iso = datetime.now(timezone.utc).isoformat()

    # Stamp dt_response on the assignee who is responding
    for entry in assigned_to:
        if entry.get('contact_id') == contact_id and not entry.get('dt_response'):
            entry['dt_response'] = now_iso

    # Record this approval
    approvals.append({
        'contact_id': contact_id,
        'name': contact_name,
        'status': status,
        'dt': now_iso,
    })
    signoff['approvals'] = approvals

    if status == 'rejected':
        signoff['status'] = 'rejected'
        signoff['assigned_to'] = assigned_to
        config['signoff'] = signoff
        type(instance).objects.filter(pk=instance.pk).update(config=config)
        return {'signoff_status': 'rejected', 'next_sequence': None}

    # Check if all required approvers have signed off
    approved_ids = {a['contact_id'] for a in approvals if a['status'] == 'approved'}

    # Activate next passive approver in sequence — stamp dt_requested
    next_sequence = None
    all_approved = True
    for entry in assigned_to:
        cid = entry.get('contact_id')
        if cid and cid not in approved_ids:
            all_approved = False
            if entry.get('status') == 'passive':
                entry['status'] = 'active'
                entry['dt_requested'] = now_iso
                entry['dt_response'] = ''
                next_sequence = entry.get('sequence')
                break

    signoff['assigned_to'] = assigned_to

    if all_approved:
        signoff['status'] = 'approved'
    else:
        signoff['status'] = 'pending'

    config['signoff'] = signoff
    type(instance).objects.filter(pk=instance.pk).update(config=config)

    # Update Action assigned_to to reflect activated approvers
    action_id = signoff.get('action_id')
    if action_id:
        try:
            Action = dj_apps.get_model('core', 'Action')
            Action.objects.filter(pk=action_id).update(assigned_to=assigned_to)
        except Exception:
            pass

    return {'signoff_status': signoff['status'], 'next_sequence': next_sequence}


__all__ = [
    'TRANSITIONS',
    'TERMINAL',
    'JOURNALIZABLE_MODELS',
    'is_journalized',
    'validate_transition',
    'validate_modification',
    'check_approval_required',
    'create_signoff_action',
    'record_signoff',
]
