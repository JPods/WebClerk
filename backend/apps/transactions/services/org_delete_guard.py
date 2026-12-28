"""A customer or vendor with business still open cannot be deleted (Bill, 2026-10-25).

"Refuse to delete a customer if it has unapplied payments, uncollected invoices, or open
orders. Users should clean these up first. Same with vendors on purchases, receipts and
payments." Payments outlive the documents they were made against, and only a user removes
or reverses one — so an org whose money or goods are still in motion stays until that is
cleaned up.

Open is measured, not read from status (statuses vary: cancelled/canceled, released,
confirmed): an order or purchase is open while a line has quantity remaining and it is not
cancelled; an invoice or receipt while its balance is not zero; a payment while it has an
amount available (unapplied). One org may be both customer and vendor, so both sides are
checked. A pre_delete receiver, so a queryset delete or the admin is stopped too.

Nor is one deleted that a posted record or a ledger row names, paid or not (Q558, Bill 2026-12-25;
finding L9-021): the delete would take the customer off records the books have closed. There is
nothing to clean up there, so the answer is to make it inactive. A merge deletes its losers through
the same door, so merging such a customer into another is refused by this too.
"""
from __future__ import annotations

from django.db.models.signals import pre_delete

CANCELLED = ('canceled',)


class OrgHasOpenBusiness(ValueError):
    pass


class OrgHasPostedBusiness(ValueError):
    pass


def open_business(org) -> list[tuple[str, list[str]]]:
    """[(what, [ida, …])] still open for this org, as customer and as vendor."""
    from apps.transactions.models import Cash, Invoice, Order, Purchase, Receipt

    def backlog(model, party):
        return (model.objects.filter(**{party: org}, lines__quantity__remaining__gt=0)
                .exclude(status__in=CANCELLED).distinct())

    def owing(model, party):
        return (model.objects.filter(**{party: org})
                .exclude(totals__balance=0).exclude(totals__balance__isnull=True))

    found = [
        ('open orders', backlog(Order, 'customer')),
        ('uncollected invoices', owing(Invoice, 'customer')),
        ('unapplied customer payments', Cash.objects.filter(customer=org).exclude(available=0)),
        ('open purchases', backlog(Purchase, 'vendor')),
        ('unpaid receipts', owing(Receipt, 'vendor')),
        ('unapplied vendor payments', Cash.objects.filter(vendor=org).exclude(available=0)),
    ]
    return [(what, [r.ida or f'#{r.pk}' for r in qs.order_by('pk')])
            for what, qs in found if qs.exists()]


def posted_business(org) -> list[tuple[str, list[str]]]:
    """[(what, [ida, …])] for each model with a posted record (dt_journaled) that names this org in any
    of its org links, and for the ledger rows that name it."""
    from apps.accounts.models import Ledger
    from apps.orgs.models.base import OrgBase
    found: dict = {}
    for link in OrgBase._meta.related_objects:
        model = link.related_model
        if any(f.name == 'dt_journaled' for f in model._meta.concrete_fields):
            rows = model.objects.filter(**{link.field.name: org.pk}, dt_journaled__gt=0)
            for pk, ida in rows.values_list('pk', 'ida'):
                found.setdefault(f'posted {model._meta.model_name} records', {})[pk] = ida or f'#{pk}'
    for pk, ida in Ledger.objects.filter(org_id=org.pk).values_list('pk', 'ida'):
        found.setdefault('ledger rows', {})[pk] = ida or f'#{pk}'
    return [(what, [rows[pk] for pk in sorted(rows)]) for what, rows in sorted(found.items())]


def _listed(found) -> str:
    return '; '.join(f"{len(idas)} {what} ({', '.join(idas[:5])}{', …' if len(idas) > 5 else ''})"
                     for what, idas in found)


def refuse_delete_with_business(sender, instance, **kwargs):
    from apps.orgs.models.base import OrgBase
    if not isinstance(instance, OrgBase):
        return
    name = getattr(instance, 'name', '') or getattr(instance, 'ida', '') or instance.pk
    posted = posted_business(instance)
    still_open = open_business(instance)
    if posted:
        clean_up = f' It also still has {_listed(still_open)}.' if still_open else ''
        raise OrgHasPostedBusiness(
            f"{name} is named on {_listed(posted)}. Those records keep their customer or vendor, so {name} is not "
            f"deleted, nor merged into another.{clean_up} To stop using it, make it inactive (is_active off).")
    if not still_open:
        return
    listed = _listed(still_open)
    raise OrgHasOpenBusiness(
        f"{name} still has {listed}. Clean these up first: complete or cancel the orders and "
        f"purchases, collect or credit the invoices, pay the receipts, and apply, remove or "
        f"reverse the payments. Then delete.")


def connect():
    pre_delete.connect(refuse_delete_with_business,
                       dispatch_uid='transactions.org_delete_guard.refuse_business')
