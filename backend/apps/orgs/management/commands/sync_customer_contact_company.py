"""Give each customer's contacts the customer's company name, by the contact's own customer link.

    manage.py sync_customer_contact_company                            # counts, per customer
    manage.py sync_customer_contact_company --apply --backup <file>    # writes Contact.company
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.models import Contact
from apps.core.services import named_backup
from apps.orgs.models import OrgBase
from apps.orgs.services.contact_linking import contacts_of


class Command(BaseCommand):
    help = "Sync Contact.company to customer OrgBase.company for linked customer contacts."

    def add_arguments(self, parser):
        parser.add_argument("--customer-id", type=int, help="Limit sync to one customer org id.")
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        customer_id = options.get("customer_id")
        apply = named_backup.asked_to_apply(self, options)

        orgs = OrgBase.objects.filter(org_type="customer")
        if customer_id:
            orgs = orgs.filter(pk=customer_id)

        total_updates = 0
        now_ms = int(timezone.now().timestamp() * 1000)

        for org in orgs.iterator():
            if not org.company:
                continue
            linked_contact_ids = list(contacts_of(org).values_list('id', flat=True))
            if not linked_contact_ids:
                continue

            qs = Contact.objects.filter(id__in=linked_contact_ids).exclude(company=org.company)
            count = qs.count()
            if not count:
                continue

            if not apply:
                self.stdout.write(
                    f"Would sync {count} contact(s) for customer {org.pk} to company={org.company!r}"
                )
            else:
                qs.update(company=org.company, dt_modified=now_ms)
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Synced {count} contact(s) for customer {org.pk} to company={org.company!r}"
                    )
                )
            total_updates += count

        self.stdout.write(f"{total_updates} contact(s) {'renamed' if apply else 'would change'}")
        if not apply:
            named_backup.say_how(self)
