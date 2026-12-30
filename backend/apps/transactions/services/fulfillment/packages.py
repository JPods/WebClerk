"""A Package after the bench: who holds what, its tracking and insurance, and what becomes of it when its
invoice or its order changes. Packing itself is fulfillment_pack.py.

A package outlives its documents, and its goods are never invoiced twice. Deleting its invoice gives the
goods back to the order's lines, as any invoice delete does, and the package is void, on no invoice. There
is no undo of a pack: delete the unposted invoice, or credit it. A package whose label was bought is never
deleted.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from django.db.models.signals import post_delete, post_save, pre_delete

from apps.core.services.behaviours import HookContext, ModelBehaviour
from apps.core.services.door import Refused
from apps.transactions.models.package import CLOSED, DELIVERED, OPEN, SHIPPED, VOID, Package

EPSILON = 1e-6
#: A label's states in which money has gone, or may have gone, to a carrier.
LABEL_PAID = ('requested', 'bought')


class PackageDeleteRefused(ValueError):
    pass


class OrderHasInvoices(ValueError):
    pass


# ── what is in packages ───────────────────────────────────────────────

def label_stands(package) -> bool:
    """A carrier label was asked for or bought for it and has not been voided or removed: money has gone, or may have gone, to a
    carrier. The one test of it, asked by the package's void, the order's end and the invoice's (ended.py; Bill, Q872)."""
    return (package.label or {}).get('state') in LABEL_PAID


def standing(**which):
    """The packages that hold goods: all but the void ones, oldest first."""
    return Package.objects.filter(**which).exclude(status=VOID).order_by('pk')


def items_of(package) -> List[dict]:
    return (package.contents or {}).get('items') or []


def quantities_in(packages) -> Dict[int, float]:
    """{order line id: quantity} in these packages."""
    out: Dict[int, float] = {}
    for package in packages:
        for row in items_of(package):
            line_id = int(row['line_id'])
            out[line_id] = round(out.get(line_id, 0) + float(row['quantity']), 6)
    return out


def _stem(order) -> str:
    """What the tags of this order's packages start with. A tag is at most 40 characters, as every ida."""
    ida = order.ida or ''
    return ida if 0 < len(ida) <= 32 else str(order.pk)


def tag(order, number: int) -> str:
    """The number a person reads and scans on the package: 1004-so-b2."""
    return f'{_stem(order)}-b{number}'


def next_number(order) -> int:
    """One more than the highest given on this order: a void package's tag is not given again."""
    found = [re.search(r'-b(\d+)$', ida or '') for ida in Package.objects.filter(order_id=order.pk).values_list('ida', flat=True)]
    return max([int(m.group(1)) for m in found if m] or [0]) + 1


def shipped_to(invoice) -> dict:
    """Where the goods of this invoice go, as it stands now."""
    held = (invoice.shipping or {}).get('ship_to') or {}
    if not held.get('full_address'):
        held = (invoice.addresses or {}).get('ship_to') or {}
    return {key: str(held.get(key) or '') for key in ('company', 'attention', 'full_address', 'phone')}


def _comment(package, text: str, source: str, user=None) -> None:
    from apps.core.services.comment_stamp import append_comment
    append_comment(package, 'process', text, user=user, source=source)


# ── the commands ──────────────────────────────────────────────────────

def _refuse(code: str, message: str, status: int = 409):
    raise Refused(status, code, message)


def _known(data: dict, allowed: tuple, verb: str) -> dict:
    """What was sent, when each of it is something this command records."""
    data = {k: v for k, v in (data or {}).items() if not k.startswith('_')}
    unknown = sorted(set(data) - set(allowed))
    if unknown or not data:
        _refuse('nothing_to_record', f'package~{verb} records {", ".join(allowed)}. '
                + (f'You sent {", ".join(unknown)}.' if unknown else 'You sent none of them.'), status=400)
    return data


def _text(value, name: str) -> str:
    if value is not None and not isinstance(value, str):
        _refuse('not_text', f'{name} is text, or empty to clear it. You sent {value!r}.', status=400)
    value = (value or '').strip()
    limit = getattr(Package._meta.get_field(name), 'max_length', None) if name in ('tracking', 'carrier', 'service') else 120
    if len(value) > limit:
        _refuse('too_long', f'{name} is at most {limit} characters.', status=400)
    return value


def _not_void(package) -> None:
    if package.status == VOID:
        _refuse('package_is_void', f'Package {package.ida} is void: it holds nothing. Pack the goods again.')


def set_tracking(ctx) -> Dict[str, Any]:
    """package~tracking {tracking?, carrier?, service?, dt_shipped?, dt_delivered?, freight_cost?}: what the
    shipper records, any of it. The dates are epoch ms UTC, and the package's status follows them.
    freight_cost is what the carrier charged us (costs.actual). Empty clears. No carrier is called."""
    from .fulfillment_pack import _number
    package = ctx.obj
    _not_void(package)
    data = _known(ctx.data, ('tracking', 'carrier', 'service', 'dt_shipped', 'dt_delivered', 'freight_cost'), 'tracking')
    if package.status == OPEN and {'dt_shipped', 'dt_delivered', 'freight_cost'} & set(data):
        _refuse('package_is_open', f'Package {package.ida} is still open: it is on no invoice. Close it on the packing screen first.')
    notes = []
    for name in ('tracking', 'carrier', 'service'):
        if name in data:
            was, now = getattr(package, name), _text(data[name], name)
            setattr(package, name, now)
            notes.append(f'{name} from {was or "none"} to {now or "none"}')
    for name, what in (('dt_shipped', 'ship date'), ('dt_delivered', 'delivery date')):
        if name in data:
            setattr(package, name, int(_number(data[name], name)))
            notes.append(f'{what} ' + ('recorded' if getattr(package, name) else 'cleared'))
    if package.dt_delivered and not 0 < package.dt_shipped <= package.dt_delivered:
        _refuse('delivered_before_shipped', f'Package {package.ida} is delivered after it is shipped. Give its ship date, '
                'on or before the delivery date.', status=400)
    if 'freight_cost' in data:
        package.costs = {**(package.costs or {}), 'actual': _number(data['freight_cost'], 'freight_cost')}
        notes.append('freight cost recorded')                       # the figure is not for everyone who reads the note
    if package.status != OPEN:
        package.status = DELIVERED if package.dt_delivered else SHIPPED if package.dt_shipped else CLOSED
    package.save()
    return {'package_id': package.pk, 'status': package.status, 'process_note': 'package~tracking: ' + '; '.join(notes)}


def insure(ctx) -> Dict[str, Any]:
    """package~insure {insured?, insured_value?, provider?, policy?, claim?, premium?}: what is known, when it is
    known, on an open package or a shipped one. What it is insured for starts from its declared value. A claim
    is made on a package that has left the bench, and holds the insurance it is made under. The premium is a
    cost (costs.insurance)."""
    from .fulfillment_pack import _number
    package = ctx.obj
    _not_void(package)
    terms, claim_keys = ('insured', 'insured_value', 'provider', 'policy'), ('number', 'dt_filed', 'amount', 'state')
    data = _known(ctx.data, (*terms, 'claim', 'premium'), 'insure')
    held, notes = dict(package.insurance or {}), []
    if set(terms) & set(data):
        if 'insured' in data:
            if not isinstance(data['insured'], bool):
                _refuse('insured_is_yes_or_no', '"insured" is true or false.', status=400)
            held['insured'] = data['insured']
        if 'insured_value' in data:
            held['insured_value'] = _number(data['insured_value'], 'insured_value')
        elif held.get('insured') and not held.get('insured_value'):
            held['insured_value'] = float((package.measure or {}).get('declared_value') or 0)
        for name in ('provider', 'policy'):
            if name in data:
                held[name] = _text(data[name], name)
        if held.get('insured') and not held.get('insured_value'):
            _refuse('insured_for_nothing', 'Say what the goods are insured for: insured_value.', status=400)
        if not held.get('insured'):
            claim = held.get('claim') or {}
            if claim.get('number') or claim.get('dt_filed'):
                _refuse('claim_filed', f'Package {package.ida} has an insurance claim, so it stays insured.')
            held['insured_value'] = 0.0
        notes.append((f"insured for {held['insured_value']:g}" if held.get('insured') else 'not insured')
                     + ''.join(f', {name} {held[name] or "none"}' for name in ('provider', 'policy') if name in data))
    if 'claim' in data:
        claim = data['claim']
        if not isinstance(claim, dict) or set(claim) - set(claim_keys):
            _refuse('not_a_claim', f'A claim is {", ".join(claim_keys)}.', status=400)
        if package.status == OPEN or not held.get('insured'):
            _refuse('nothing_to_claim', f'Package {package.ida} is ' + ('still open.' if package.status == OPEN else 'not insured.'))
        new = dict(held.get('claim') or {})
        for name in ('number', 'state'):
            if name in claim:
                new[name] = _text(claim[name], name)
        if 'amount' in claim:
            new['amount'] = _number(claim['amount'], 'amount')
        if 'dt_filed' in claim:
            new['dt_filed'] = int(_number(claim['dt_filed'], 'dt_filed')) or None
        held['claim'] = new
        notes.append(f"claim {new.get('number') or 'recorded'}")
    if 'premium' in data:
        package.costs = {**(package.costs or {}), 'insurance': _number(data['premium'], 'premium')}
        notes.append('premium recorded')
    package.insurance = held
    package.save()
    return {'package_id': package.pk, 'process_note': 'package~insure: ' + '; '.join(notes)}


def void(ctx) -> Dict[str, Any]:
    """package~void: an open package is given up and its goods are the order's to pack again. One on an
    invoice is not: the invoice is what is corrected."""
    package = ctx.obj
    _not_void(package)
    if package.status != OPEN or package.invoice_id:
        _refuse('package_is_invoiced', f'Package {package.ida} is on an invoice. Delete that invoice if it is not '
                'journalized, and the package is void and its goods are back on the order. If it is, make a credit memo.')
    if label_stands(package):
        _refuse('label_bought', f'Package {package.ida} has a carrier label. Void the label first: {VOID_LABEL}.')
    package.status = VOID
    package.save()
    return {'package_id': package.pk, 'status': VOID, 'process_note': 'package~void: its goods are the order\'s to pack again'}


#: How a person voids a label, as the screen spells it. Every refusal that a standing label causes names it (Bill, Q872).
VOID_LABEL = 'open the package and choose Workflow, Void label'
#: What a save that sent one of a package's kept columns is told (save.not_saved_message), in place of the request text a
#: superuser's unlock takes: no screen sends that, and it was shown to the owner (browser walk 2026-12-30, defect 28).
BY_ITS_COMMANDS = (f'A package is changed by its own commands, not by a save. To void a label: {VOID_LABEL}. Its contents, '
                   f'carrier, service and tracking are set on the packing screen: Workflow, Pack on its order, or Workflow, '
                   f'Packages on its invoice.')


def _asks_carrier(package):
    """The carrier that can void this label itself, or None: labels are bought here (carriers.base.LABELS_OFFERED), the package
    names the Connection it was bought through, and that carrier has a cancel call of its own."""
    from apps.sync.models.connection import Connection
    from .carriers import base
    if not base.LABELS_OFFERED or not package.connection_id:
        return None
    connection = Connection.objects.filter(pk=package.connection_id).first()
    if connection is None or base.carrier_class(connection).cancel_shipment is base.CarrierBase.cancel_shipment:
        return None
    return base.get_carrier(connection)


def void_label(ctx) -> Dict[str, Any]:
    """package~void_label {reason?}: the way out for a package whose label stands (label_stands), and for the invoice or order
    that label keeps from ending (Bill, Q872: "reject and coach until the label has been removed or voided").

    Where the carrier can void it (_asks_carrier), the carrier is asked, and the label is voided only when it says so: no answer,
    or no, changes nothing. Where it cannot (a label made outside this system, a carrier with no cancel call, labels not bought
    here), the person says it is voided and why; who, when and why are kept on the package. We coach; we do not police."""
    from django.utils import timezone
    package = ctx.obj
    if not label_stands(package):
        said = (package.label or {}).get('state') or 'none'
        _refuse('no_label_to_void', f'Package {package.ida} has no carrier label that stands (its label is {said}). Nothing was changed.')
    data = {k: v for k, v in (ctx.data or {}).items() if not k.startswith('_')}
    unknown = sorted(set(data) - {'reason'})
    if unknown:
        _refuse('nothing_to_record', f'package~void_label takes a reason. You sent {", ".join(unknown)}.', status=400)
    reason = _text(data.get('reason'), 'reason')
    carrier = _asks_carrier(package)
    if carrier is not None:
        if not package.tracking:
            _refuse('no_tracking_number', f'Package {package.ida} has no tracking number to give {carrier.carrier_name}. Enter it '
                    '(Tracking), then void the label again.')
        if not carrier.cancel_shipment(package.tracking):        # unreachable or unclear is the carrier's own refusal, raised
            _refuse('label_not_voided', f'{carrier.carrier_name} did not void the label of package {package.ida} ({package.tracking}). '
                    'Nothing was changed. Void it with the carrier, or ask them why it cannot be voided.')
        how = f'by {carrier.carrier_name}, which confirmed it'
    else:
        if not reason:
            _refuse('reason_required', f'Say why the label of package {package.ida} is void (reason): for example, "voided on the '
                    'carrier\'s site, refund requested". No carrier is asked here, so your word is the record.', status=400)
        how = 'by hand; no carrier was asked'
    was = (package.label or {}).get('state')
    package.label = {**(package.label or {}), 'state': 'voided', 'dt_voided': int(timezone.now().timestamp() * 1000)}
    package.save()
    # The door stamps the note with who and when (verbs._process_note): that, with dt_voided, is the record of a hand's word.
    return {'package_id': package.pk, 'label_state': 'voided', 'asked_carrier': carrier is not None,
            'process_note': f'package~void_label: label voided {how}; it was {was}.' + (f' Reason: {reason}' if reason else '')}


def barcode(ctx) -> Dict[str, Any]:
    """package~barcode: the package's ida as a Code 128 bar code, one character a module: 1 a bar, 0 a space.
    The printed tag draws it; a scanner reads back the ida. Writes nothing."""
    from barcode import Code128
    return {'package_id': ctx.obj.pk, 'bars': Code128(ctx.obj.ida).build()[0]}


class PackageBehaviour(ModelBehaviour):
    """A package answers to the lock on its document: a locked order or invoice holds its packages too."""

    def _locked(self, ctx: HookContext) -> None:
        from apps.transactions.models import Invoice, Order
        from apps.transactions.services.document_lock import refuse_if_locked
        package = ctx.obj
        model, pk = (Invoice, package.invoice_id) if package.invoice_id else (Order, package.order_id)
        document = model.objects.filter(pk=pk).first()
        if document is not None:
            refuse_if_locked(ctx, document=document)

    before_tracking = before_insure = before_void = before_void_label = _locked

    def rows_visible_to(self, actor, rows):
        """A rep reads the packages of the orders they read, a customer those of the invoices they read: the
        document says whose the goods are."""
        from apps.core.services.access import is_portal
        document = 'order' if getattr(actor, 'role', '') == 'rep' else 'invoice' if is_portal(actor) else ''
        if not document:
            return rows
        from apps.core.services.record_serialize import visible_queryset
        return rows.filter(**{f'{document}_id__in': visible_queryset(document, actor=actor)[1].order_by().values('pk')})


# ── when a document changes ───────────────────────────────────────────

def follow_invoice(invoice) -> List[str]:
    """After the invoice's lines are saved: its packages hold no more of a line than it has. What a line was
    lowered by, or a line taken off, comes out of the last package that holds it, and one left empty is void.
    Returns what was done, in words. Nothing is refused."""
    packages = list(standing(invoice_id=invoice.pk).select_for_update())
    if not packages:
        return []
    on_invoice: Dict[int, float] = {}
    for line in invoice.lines.all():
        source_id = ((line.refs or {}).get('source') or {}).get('order_line_id')
        if source_id:
            on_invoice[int(source_id)] = on_invoice.get(int(source_id), 0) + float((line.quantity or {}).get('active') or 0)
    said, changed = [], {}
    for line_id, held in quantities_in(packages).items():
        extra = round(held - max(on_invoice.get(line_id, 0), 0), 6)
        for package in reversed(packages):
            for row in items_of(package):
                if extra <= EPSILON or int(row['line_id']) != line_id:
                    continue
                quantity, weight = float(row['quantity']), float(row['weight'])
                out = min(extra, quantity)
                gone = round(weight * out / quantity, 3)
                row['quantity'], row['weight'] = round(quantity - out, 6), round(weight - gone, 3)
                # The typed weight was of the package as it was: it stands on its goods and carton now. Who
                # confirmed that weight stays in the package's comments.
                goods = round(max(0.0, float(package.measure['goods_weight']) - gone), 3)
                package.measure.update(goods_weight=goods, weight=round(goods + package.measure['tare'], 3) if goods else 0.0,
                                       weighed=False, weight_confirmed=False, confirmed_by='', dt_confirmed=0)
                extra = round(extra - out, 6)
                said.append(f'{out:g} {row["ida"] or "of a line"} out of {package.kind} {package.ida}')
                changed.setdefault(package.pk, (package, []))[1].append(f'{out:g} {row["ida"] or "of a line"}')
    for package, gone in changed.values():
        package.contents['items'] = [row for row in items_of(package) if float(row['quantity']) > EPSILON]
        _comment(package, f'Out of this package, as invoice {invoice.ida} was lowered: {", ".join(gone)}', 'invoice')
        if not package.contents['items']:
            package.status, package.invoice_id = VOID, 0
        package.save()
    return [f'The packages follow the invoice: {"; ".join(said)}.'] if said else []


def follow_customer(sender, instance, created=False, **kwargs) -> None:
    """A package is for the customer of its invoice, or of its order while it is on none."""
    if created:
        return
    which = {'invoice_id': instance.pk} if sender.__name__ == 'Invoice' else {'order_id': instance.pk, 'invoice_id': 0}
    for package in Package.objects.filter(**which).exclude(customer_id=instance.customer_id or 0):
        package.customer_id = instance.customer_id or 0
        package.save()


def open_on(order_id: int):
    """The order's packages still at the bench."""
    return Package.objects.filter(order_id=order_id, status=OPEN).order_by('pk')


def void_with_order(sender, instance, created=False, **kwargs) -> None:
    """The order has ended, completed or canceled by any door: what was set aside in its open packages is not
    shipping, so they are void, as its open backorders are closed."""
    from apps.transactions.services.validate_status import COMPLETING, NEGATING, own_word
    if created or own_word(instance) not in NEGATING | COMPLETING:     # the words every other rule reads as ended or finished
        return
    for package in open_on(instance.pk).select_for_update():
        if label_stands(package):
            _refuse('label_bought', f'Package {package.ida} is open and has a carrier label. Void the label before the order ends: {VOID_LABEL}.')
        package.status = VOID
        _comment(package, f'Void: order {instance.ida} is {instance.status}, so what was set aside in it is not shipping.', 'order')
        package.save()


def void_with_invoice(sender, instance, **kwargs) -> None:
    """The invoice is gone and its goods are the order's again: its packages are void, on no invoice."""
    for package in Package.objects.select_for_update().filter(invoice_id=instance.pk).order_by('pk'):
        was, package.status, package.invoice_id = package.status, VOID, 0
        _comment(package, f'Void: invoice {instance.ida} was deleted, so its goods are back on the order. '
                          f'The package was {was}.', 'invoice')
        package.save()


def refuse_order_with_invoices(sender, instance, **kwargs) -> None:
    """An order with an invoice that still counts is not deleted, as it is not canceled: one rule, reversal.live_invoices
    (Bill, Q735, and 2026-12-29: one whose invoices are all void may go). It goes with its open packages."""
    from apps.transactions.services import reversal
    idas = [invoice.ida or f'#{invoice.pk}' for invoice in reversal.live_invoices(instance)]
    if idas:
        listed = ', '.join(idas[:5]) + (f' and {len(idas) - 5} more' if len(idas) > 5 else '')
        raise OrderHasInvoices(f'Order {instance.ida or instance.pk} has {"an invoice" if len(idas) == 1 else "invoices"} '
                               f'({listed}) that still {"counts" if len(idas) == 1 else "count"}, so it cannot be deleted. Void each '
                               f'one that is not journalized; a journalized one is reversed by credit memo.')
    for package in Package.objects.filter(order_id=instance.pk, status=OPEN):
        package.delete()


def refuse_package_delete(sender, instance, **kwargs) -> None:
    label = instance.label or {}
    if label_stands(instance) or label.get('dt_bought'):
        raise PackageDeleteRefused(f'Package {instance.ida} had a carrier label bought for it, so its record is kept.')
    if instance.invoice_id:
        raise PackageDeleteRefused(f'Package {instance.ida} is the record of what an invoice shipped, so it is kept. '
                                   'Delete the invoice if it is not journalized, or make a credit memo.')


def connect() -> None:
    from apps.transactions.models import Invoice, Order
    uid = 'transactions.packages.'
    post_delete.connect(void_with_invoice, sender=Invoice, dispatch_uid=uid + 'void_with_invoice')
    for model in (Invoice, Order):
        post_save.connect(follow_customer, sender=model, dispatch_uid=f'{uid}follow_customer.{model.__name__}')
    post_save.connect(void_with_order, sender=Order, dispatch_uid=uid + 'void_with_order')
    pre_delete.connect(refuse_order_with_invoices, sender=Order, dispatch_uid=uid + 'refuse_order_with_invoices')
    pre_delete.connect(refuse_package_delete, sender=Package, dispatch_uid=uid + 'refuse_package_delete')


def register_commands() -> None:
    from apps.core.services.access import OPERATIONS_ROLES
    from apps.core.services.behaviours import register
    from apps.core.services.verbs import register_command
    register('package', PackageBehaviour())
    register_command('package', 'tracking', set_tracking, says=('package_id',), roles=OPERATIONS_ROLES)
    register_command('package', 'insure', insure, says=('package_id',), roles=OPERATIONS_ROLES)
    register_command('package', 'barcode', barcode, says=('package_id', 'bars'), roles=OPERATIONS_ROLES)
    register_command('package', 'void', void, says=('package_id',), roles=OPERATIONS_ROLES)
    register_command('package', 'void_label', void_label, says=('package_id', 'label_state', 'asked_carrier'), roles=OPERATIONS_ROLES)
