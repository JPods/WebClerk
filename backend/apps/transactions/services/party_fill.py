"""A document takes its party's values when its customer or vendor is set or changed (readme
106 rule 3; Bill, 2026-11-07: "On assigning a customer, the quote reloads with that customer's
values"). The org's values replace the defaulted fields — not only blanks — except a field the
same payload carries, which is the person's; where the org has none, the model's company
default stays. One formula, on the server: the form saves the pick and reloads what the save
returns (server is truth). The client-side fill (applyCustomerDefaults) is gone.

A customer gives a sale its terms, price level, source_name, bill-to and ship-to blocks (addresses, emails,
phones — the org's own blocks, else its company and primary contact), attention, ship_via and
sales tax (exempt, or the jurisdiction the org names, else the ship-to ZIP), and whatever its own
config.defaults.fields names (a carrier, a priority, days needed, a rep — what the org has no column
for; the lead, readme 106). A vendor gives a purchase or receipt its terms and
source, and a purchase its ``vendor`` block (who we buy from); the bill-to and ship-to of a
purchase are the company's own.

A customer also gives a quote, an order or an invoice that names no contact yet its primary contact as the
document's contact (Bill, 2026-12-30, Q886: "yes"; ``_take_primary_contact``). Never over a contact a person
chose; a customer with no primary contact is said, with where a contact is chosen. When the customer is changed,
a contact who is not one of the new customer's is switched to the new customer's primary contact (Q895: "switch.").

Three more fills (Bill, 2026-11-11 and 11-12):
- ``take_party_from``: the form's ship-to search and its contacts button send the signal
  ``_party_from: {role, model, id}`` (contact or customer) with a save; that block (bill_to,
  ship_to, or the document's own contact) is taken from that record — a drop shipment.
  An explicit choice: it replaces what was there. A sale's tax follows the new address.
- ``take_company_blocks``: a purchase's blank bill-to and ship-to take the company's own, from
  the company profile's ``company.addresses.bill_to`` / ``.ship_to`` (with ``phones`` and
  ``emails`` beside them — the shape every org carries, ``contact_id`` included). A blank
  ship-to is the bill-to; a blank bill-to is the company's name and main address.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from common.schemas.aspects import party_roles, roles_filled_by

#: What each party gives: the document fields and the org fields they come from.
SCALARS = {'customer': ('terms', 'price_level', 'source_name'), 'vendor': ('terms', 'source_name')}
#: The documents that take their customer's primary contact as their own when they name none (Q886).
TAKES_PRIMARY_CONTACT = ('quote', 'order', 'invoice')
#: What the person is told by name when a change of party changes it.
SAID = {'terms': 'Terms', 'price_level': 'Price level'}
ASPECTS = ('addresses', 'emails', 'phones')
_ZIP = re.compile(r'\b(\d{5})(?:-\d{4})?\s*$')


def take_party(ctx) -> None:
    """The document's before_save: when its customer or vendor changed in this save, take it."""
    obj = ctx.obj
    names = {f.name for f in obj._meta.concrete_fields}
    if ctx.model_key == 'order' and 'customer' in ctx.changed:
        _refuse_if_invoiced(ctx)
    for party in ('customer', 'vendor'):
        if party in names and party in ctx.changed and getattr(obj, f'{party}_id', None):
            _take(ctx, getattr(obj, party), party, names)


def _was_party(ctx, party: str):
    """The id of the party the stored document had, or None."""
    return (ctx.was.get(party) or ctx.was.get(f'{party}_id')) if ctx.is_update else None


def _refuse_if_invoiced(ctx) -> None:
    """An order's customer changes only while the order has no invoice (Bill, 2026-12-28, Q810: "only if there are
    no invoices"): the invoice was made to the customer the order had."""
    from apps.core.services.door import Refused
    from apps.core.services.record_serialize import visible_queryset
    from apps.transactions.services.order_invoices import invoices_of
    if not _was_party(ctx, 'customer'):
        return
    made = list(invoices_of(ctx.obj.pk).order_by('pk').values_list('pk', flat=True))
    if not made:
        return
    named = [ida or f'#{pk}' for pk, ida in visible_queryset('invoice', actor=ctx.actor)[1].filter(pk__in=made)
             .order_by('pk').values_list('pk', 'ida')[:8]]           # the count is the order's; the names, those they may read
    which = f' ({", ".join(named)})' if named else ''
    raise Refused(409, 'order_has_invoices',
                  f'This order has {len(made)} invoice{"" if len(made) == 1 else "s"}{which}, '
                  f'so its customer was not changed: an invoice goes to the customer the order was for. '
                  f'Make a new order for the other customer.', {'invoices': len(made)})


#: What a party block may be taken from (the ship-to search's tick box picks which is searched;
#: the party's own contacts are listed by the form's contacts button).
PARTY_FROM_SOURCES = ('contact', 'customer')
#: The document's own contact: its ``contact`` field and attention, not a block.
CONTACT_ROLE = 'contact'


def take_party_from(ctx) -> None:
    """The document's before_save: the block the ``_party_from`` signal names — bill_to, ship_to,
    or the document's own contact — taken from the contact or customer it names (Bill,
    2026-11-11: a drop shipment; 2026-12-10: "easily change between already existing contacts
    primary, bill_to, and ship_to"). One role per signal; the others stay as they are. Refused,
    never dropped, when the signal is wrong."""
    signal = ctx.data.get('_party_from')
    if signal is None:
        return
    from apps.core.services.door import Refused
    from apps.core.services.record_serialize import visible_queryset
    role, model, pk = ((signal.get('role'), signal.get('model'), signal.get('id'))
                       if isinstance(signal, dict) else (None, None, None))
    obj = ctx.obj
    names = {f.name for f in obj._meta.concrete_fields}
    roles = tuple(r for r in party_roles(ctx.model_key) if 'addresses' in names)
    if 'contact' in names:
        roles += (CONTACT_ROLE,)
    if model not in PARTY_FROM_SOURCES or not isinstance(pk, int) or isinstance(pk, bool) or not role:
        raise Refused(400, 'bad_party_from',
                      'Say what is taken from whom: "_party_from": {"role": '
                      f'{" or ".join(repr(r) for r in roles) or "a party block"}, '
                      '"model": "contact" or "customer", "id": <its id>}.', {'_party_from': signal})
    if role not in roles:
        raise Refused(400, 'no_party_role',
                      f'A {ctx.model_key} has no {role}: it has {", ".join(roles) or "no party blocks"}.',
                      {'_party_from': signal, 'roles': list(roles)})
    _cls, qs = visible_queryset(model, actor=ctx.actor)
    source = qs.filter(pk=pk).first()
    if source is None:
        raise Refused(404, 'party_from_not_found',
                      f'{model.capitalize()} #{pk} is not one you can take a {role} from.', {'_party_from': signal})
    label = role.replace('_', '-').capitalize()
    if role == CONTACT_ROLE:
        if model != 'contact':
            raise Refused(400, 'bad_party_from', "A document's contact is a contact.", {'_party_from': signal})
        obj.contact_id = source.pk
        attention = (source.attention or source.get_full_name() or '').strip()
        if 'attention' in names:
            obj.attention = attention
        ctx.messages.append(f'{label} set from contact {attention or f"#{pk}"}.')
        return
    if model == 'customer':
        snapshot = source.build_company_snapshot()
        block = _block(source, role, snapshot, fallback=_block(source, 'bill_to', snapshot))
    else:
        from apps.orgs.services.party_from_contact import party_values
        values = party_values(source, None)
        block = {'addresses': {k: values['addresses'].get(k) for k in
                               ('contact_id', 'company', 'attention', 'full_address', 'instructions')},
                 'emails': {'email': values['emails']['email']},
                 'phones': {'number': values['phones']['number']}}
    _write_block(obj, names, role, block)
    if (role == 'ship_to' and 'customer' in names and getattr(obj, 'customer_id', None)
            and 'finance' in names and 'finance' not in ctx.data):
        _tax(ctx, obj.customer, block['addresses'].get('full_address') or '')
    who = block['addresses'].get('company') or block['addresses'].get('attention') or f'{model} #{pk}'
    ctx.messages.append(f'{label} set from {model} {who}.')


def take_exchange_rate(ctx) -> None:
    """A document made in another currency takes the company's current rate; after that it changes only when
    a person changes it (Bill, 2026-12-28, Q805: "Transaction records created in foreign currencies take the
    current approved value. It is to change, users must change it.").

    The currency is the one the document names (finance.exchange_currency), else its party's
    (config.defaults.formatting.currency). ``dt_exchange`` marks a rate the server took: a typed one has none,
    so a document converted or cloned from this one carries a typed rate and takes the day's in place of a taken one."""
    from apps.accounts.services.exchange_rates import NoRate, stamp
    obj = ctx.obj
    names = {f.name for f in obj._meta.concrete_fields}
    if 'finance' not in names or getattr(obj, 'dt_journaled', 0):
        return
    finance = obj.finance if isinstance(obj.finance, dict) else {}
    was = (ctx.was.get('finance') or {}) if ctx.is_update else {}
    rate, currency = finance.get('exchange_rate'), str(finance.get('exchange_currency') or '')
    renamed = ctx.is_update and currency != str(was.get('exchange_currency') or '')
    typed = rate and (rate != was.get('exchange_rate') if ctx.is_update else not finance.get('dt_exchange'))
    if typed:
        if finance.get('dt_exchange'):
            obj.finance = {**finance, 'dt_exchange': None}       # a person's now
        return
    moved = [p for p in ('customer', 'vendor') if p in names and p in ctx.changed]
    if ctx.is_update and not renamed and not moved:
        return
    party = next((org for org in (getattr(obj, p, None) for p in ('customer', 'vendor') if p in names) if org), None)
    if not currency or (ctx.is_update and moved and not renamed):
        currency = _party_currency(party)
    none = {'exchange_rate': None, 'exchange_currency': '', 'dt_exchange': None}
    if not currency:
        if finance.get('exchange_rate') or finance.get('exchange_currency'):
            obj.finance = {**finance, **none}
        return
    try:
        taken = stamp(currency)
    except NoRate as e:
        obj.finance = {**finance, **none, 'exchange_currency': currency.upper()}
        ctx.messages.append(f'{e} Then type it on this document: without a rate, no exchange gain or loss is recorded.')
        return
    if taken or finance.get('exchange_currency'):
        obj.finance = {**finance, **(taken or none)}
    if taken:
        ctx.messages.append(f"Exchange rate {taken['exchange_rate']:g} {taken['exchange_currency']}, the company's rate "
                            f"now, was taken. To use another, change it on the document.")


def _party_currency(org) -> str:
    """The currency a customer or vendor deals in, or '' for the company's own."""
    defaults = ((getattr(org, 'config', None) or {}).get('defaults') or {}) if org else {}
    return str((defaults.get('formatting') or {}).get('currency') or '')


def take_company_blocks(ctx) -> None:
    """The blocks the table gives to the company (a purchase's bill-to and ship-to) take the company's own when blank: we are billed, and goods
    bought come to us unless someone says otherwise (the ship-to search, a drop shipment).
    Only a blank block is filled."""
    from types import SimpleNamespace
    from apps.core.services.company_profile import company_config
    obj = ctx.obj
    company = company_config('company')
    name = (company.get('name') or company.get('legal_name') or '').strip()
    own = SimpleNamespace(company=name, **{a: company.get(a) if isinstance(company.get(a), dict) else {}
                                           for a in ASPECTS})
    snapshot = {'contact_id': None, 'attention': '', 'full_address': (company.get('address_full') or '').strip(),
                'email': company.get('email') or '', 'phone': company.get('phone') or ''}
    bill_to = _block(own, 'bill_to', snapshot)
    blocks = {role: _block(own, 'ship_to', snapshot, fallback=bill_to) if role == 'ship_to' else bill_to
              for role in roles_filled_by(ctx.model_key, 'company')}
    if not blocks:
        return
    names = {f.name for f in obj._meta.concrete_fields}
    for role, block in blocks.items():
        current = (obj.addresses or {}).get(role) or {}
        if current.get('company') or current.get('full_address'):
            continue
        if block['addresses']['company'] or block['addresses']['full_address']:
            _write_block(obj, names, role, block)      # else no company profile yet: nothing to take


def _write_block(obj, names: set, role: str, block: Dict[str, Dict]) -> None:
    for aspect in ASPECTS:
        if aspect in names:
            current = dict(getattr(obj, aspect) or {})
            current[role] = dict(block[aspect])
            setattr(obj, aspect, current)


def _take(ctx, org, party: str, names: set) -> None:
    from apps.core.services.defaults import model_defaults, named_term
    obj, model_key, data = ctx.obj, ctx.model_key, ctx.data
    company = model_defaults(model_key)
    for field in SCALARS[party]:
        if field not in names or field in data:
            continue
        value = getattr(org, field, None) or company.get(field)
        if field == 'source_name':
            value = _listed(model_key, field, value)          # the document list's spelling, else none
        if value:
            value = named_term(value) if field == 'terms' else value
        elif field != 'source_name' and _was_party(ctx, party):
            value = obj._meta.get_field(field).get_default() or ''    # never the last party's (Q810)
        else:
            continue
        held = getattr(obj, field, None) or ''
        setattr(obj, field, value)
        if field != 'source_name' and value != held and _was_party(ctx, party):
            ctx.messages.append(f'{SAID[field]} changed from {held or "none"} to {value or "none"}, '
                                f"as {org.company or f'the new {party}'} has.")

    snapshot = org.build_company_snapshot()          # contact-driven: attention, address, phone, email
    # The blocks this party fills on this document (the one table: aspects.DOCUMENT_PARTIES).
    # The org's own bill_to block is who it is; a ship_to it has not split is the same.
    party_block = _block(org, 'bill_to', snapshot)
    blocks = {role: _block(org, 'ship_to', snapshot, fallback=party_block) if role == 'ship_to' else party_block
              for role in roles_filled_by(model_key, party)}
    for aspect in ASPECTS:
        if aspect not in names or aspect in data:
            continue
        current = dict(getattr(obj, aspect) or {})
        for role, block in blocks.items():
            current[role] = {**(current.get(role) or {}), **block[aspect]}
        setattr(obj, aspect, current)
    if 'attention' in names and 'attention' not in data:
        obj.attention = party_block['addresses']['attention']
    # The org's own defaults for its documents (config.defaults.fields — what the org has no
    # column for: a carrier, a priority, days needed, a rep), over the model's, under the payload.
    from apps.core.services.defaults import org_defaults, resolve
    for key, value in org_defaults(org).items():
        field, value = resolve(key, value)
        if field not in names or field in data:
            continue
        if field in ('ship_via', 'priority'):
            value = _listed(model_key, field, value)         # the document list's spelling, else none
        if value not in (None, ''):
            setattr(obj, field, value)
    if party == 'customer' and 'finance' in names and 'finance' not in data:
        _tax(ctx, org, blocks.get('ship_to', party_block)['addresses'].get('full_address', ''))
    if party == 'customer' and model_key in TAKES_PRIMARY_CONTACT and 'contact' in names:
        _take_primary_contact(ctx, org)


def _take_primary_contact(ctx, org) -> None:
    """The customer's primary contact becomes the document's contact, when the document names none (Bill,
    2026-12-30, Q886), and when its customer is changed and the contact it names is not one of the new customer's
    (Q895, Bill: "switch."): a contact of another customer does not stay on the document. With no primary contact
    to switch to, the old customer's contact is taken off and that is said. The person's own choice stands: a
    contact this save names (it is on the document by now, and is not the one it had), the "contact" button's
    signal in it, one the document already names while its customer stays, and one who is also a contact of the
    new customer. The automatic emails go to the document's contact, at their own events and no other
    (notify_email): this fill sends nothing."""
    from apps.core.models import Contact
    from apps.transactions.services.email_documents import WHERE_THE_CONTACT_IS_CHOSEN as where
    obj, data = ctx.obj, ctx.data
    signal = data.get('_party_from')
    if isinstance(signal, dict) and signal.get('role') == CONTACT_ROLE:
        return                              # the "contact" button in this same save (take_party_from)
    company = org.company or f'customer #{org.pk}'
    # Said to the person who chose the customer in this save. A document the server makes from another (To Invoice,
    # Clone: the customer is the server's, ctx.servers) is filled the same way, and its command says its own.
    say = (lambda _words: None) if ctx.servers & {'customer', 'customer_id'} else ctx.messages.append
    if obj.contact_id:
        from apps.orgs.services.contact_linking import contacts_of
        had_customer = _was_party(ctx, 'customer')
        had_contact = _was_party(ctx, CONTACT_ROLE)
        if (not had_customer or had_customer == org.pk          # the customer stays, or is the document's first
                or obj.contact_id != had_contact                # a contact this save names
                or contacts_of(org).filter(pk=obj.contact_id).exists()):
            return
    primary = Contact.objects.filter(pk=org.contact_id).first() if org.contact_id else None
    if primary is None:
        obj.contact_id = None
        say(f'{company} has no primary contact, so this {ctx.model_key} names no contact and is not emailed. '
            f'{where}.')
        return
    obj.contact_id = primary.pk
    name = (primary.attention or primary.get_full_name() or '').strip() or f'#{primary.pk}'
    say(f"Contact set to {name}, {company}'s primary contact.")


def _listed(model_key: str, field: str, value: Any) -> Optional[str]:
    """An org's value in the document list's own spelling (Riverside's config said 'USPS', the
    quote list says 'usps'); none when the list lacks it — the door refuses code writing an
    unlisted value (Bill, 2026-11-04), and a party fill is code. The sweep repairs the org."""
    if not value:
        return None
    from apps.core.services import select_lists
    listed = select_lists.lists(model_key).get(field)
    if not listed:
        return str(value)
    return next((str(v) for v in listed if str(v).lower() == str(value).lower()), None)


def _block(org, role: str, snapshot: Dict[str, Any], fallback: Optional[Dict[str, Dict]] = None) -> Dict[str, Dict]:
    """One party block from the org's own ``<aspect>.<role>``; an empty one from the fallback
    block (a ship-to is the bill-to until split), else from the org's company snapshot."""
    addr = dict((org.addresses or {}).get(role) or {})
    email = dict((org.emails or {}).get(role) or {})
    phone = dict((org.phones or {}).get(role) or {})
    if not (addr.get('company') or addr.get('full_address')):
        addr = dict(fallback['addresses']) if fallback else {
            'contact_id': snapshot.get('contact_id'), 'company': org.company or '',
            'attention': snapshot.get('attention') or '', 'full_address': snapshot.get('full_address') or '',
            'instructions': ''}
    if not email.get('email'):
        email = dict(fallback['emails']) if fallback else {'email': snapshot.get('email') or ''}
    if not phone.get('number'):
        phone = dict(fallback['phones']) if fallback else {'number': snapshot.get('phone') or ''}
    return {
        'addresses': {k: addr.get(k) for k in ('contact_id', 'company', 'attention', 'full_address', 'instructions')},
        'emails': {'email': email.get('email') or ''},
        'phones': {'number': phone.get('number') or ''},
    }


#: What the tax lookup writes on a sale's finance, and what each is when there is no rate.
NO_TAX = {'sales_tax_id': 0, 'sales_tax_name': '', 'sales_tax_rate': None, 'cost_tax_rate': None,
          'tax_on_shipping_rate': None}


def _tax(ctx, org, ship_address: str) -> None:
    """Sales tax from the customer: exempt, else the jurisdiction it names, else the ship-to ZIP
    (one lookup for every case, tax_resolve). The previous customer's tax never stays: when no rate
    is found the document holds none, and a person whose document loses its rate is told."""
    from apps.transactions.services.pricing.tax_resolve import apply_tax_to_finance
    obj = ctx.obj
    tax: Dict[str, Any] = dict(NO_TAX)
    code = getattr(org, 'tax_exempt_code', '') or ''
    if code and code != 'DoTax':
        tax.update(sales_tax_rate=0, sales_tax_name='Exempt')
    else:
        tax['sales_tax_id'] = getattr(org, 'tax_jurisdiction_id', None) or 0
        match = _ZIP.search(ship_address or '')
        apply_tax_to_finance(tax, zip_code=match.group(1) if match else '', force=True)
        if tax['sales_tax_rate'] is None:
            if not any((obj.finance or {}).get(key) for key in NO_TAX):
                return                               # it holds no tax: there is nothing to take off
            tax = dict(NO_TAX)
            if obj.finance.get('sales_tax_rate'):
                ctx.messages.append(
                    f'No sales tax rate was found for {org.company or "this customer"}, so the last rate was taken '
                    f'off. Give the customer a tax jurisdiction, end the ship-to address with a ZIP code, or type '
                    f'the rate.')
    obj.finance = {**(obj.finance or {}), **tax}
