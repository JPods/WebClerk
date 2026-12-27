"""
seed_demo — Seed curated demo data for training and demonstration.

Usage:
    python manage.py seed_demo
    python manage.py seed_demo --force   # delete demo data and re-seed

Creates realistic demo data showing the full commerce cycle:
  - 5 customers (different types: retail, wholesale, team, online, school)
  - 1 vendor (baseball equipment supplier)
  - 12 items (bats, balls, gloves, bags, kit with BOM)
  - 3 complete transaction cycles (quote → order → invoice → cash)

All demo records are tagged refs.source="demo-baseline" for clean removal
via remove_demo_data.
Runs only on data declared demo, training or dev (services/data_set.py).
Prerequisites: seed_freshstart must have run first (GL accounts, terms required).
"""
import uuid as _uuid
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.products.models import Item
from apps.products.models.bill_of_material import BillOfMaterial
from apps.core.models.contact import Contact
from apps.core.services import data_set
from apps.core.services.access import NEW_RECORD_LEVEL
from apps.orgs.models import OrgBase


DEMO_SOURCE = 'demo-baseline'

# ─── GL defaults for all demo items ─────────────────────────────────────
ITEM_GLS = {
    'revenue': '4000-sales_revenue',
    'cogs': '5000-cost_of_goods_sold',
    'inventory': '1200-inventory',
}

# ─── Items ───────────────────────────────────────────────────────────────
ITEMS = [
    # Bats
    {'ida': 'BAT-01', 'name': 'Louisville Slugger Omaha XS Adult Bat (-3)',
     'description': 'BBCOR certified, 33/30, aluminum alloy',
     'price': {'base': '199.95', 'A': '179.95', 'B': '169.95', 'C': '159.95'},
     'cost': {'standard': '89.00', 'avg': '89.00', 'currency': 'USD'},
     'kind': 'sale'},
    {'ida': 'BAT-02', 'name': 'Rawlings Plasma Gold Adult Bat (-3)',
     'description': 'Composite barrel, 34/31, BBCOR',
     'price': {'base': '229.95', 'A': '206.95', 'B': '195.95', 'C': '183.95'},
     'cost': {'standard': '102.00', 'avg': '102.00', 'currency': 'USD'},
     'kind': 'sale'},
    {'ida': 'BAT-03', 'name': 'Louisville Fungo Bat 36"',
     'description': 'Practice fungo bat, ash wood',
     'price': {'base': '44.00', 'A': '39.60', 'B': '37.40', 'C': '35.20'},
     'cost': {'standard': '18.50', 'avg': '18.50', 'currency': 'USD'},
     'kind': 'sale'},

    # Balls
    {'ida': 'BALL-01', 'name': 'Dz. Official League Baseballs',
     'description': 'Dozen regulation baseballs, full-grain leather, raised seams',
     'price': {'base': '29.00', 'A': '26.10', 'B': '24.65', 'C': '23.20'},
     'cost': {'standard': '12.50', 'avg': '12.50', 'currency': 'USD'},
     'kind': 'sale'},
    {'ida': 'BALL-02', 'name': 'Dz. Little League Baseballs',
     'description': 'Dozen Little League approved baseballs',
     'price': {'base': '8.00', 'A': '7.20', 'B': '6.80', 'C': '6.40'},
     'cost': {'standard': '4.00', 'avg': '4.00', 'currency': 'USD'},
     'kind': 'sale'},
    {'ida': 'BALL-03', 'name': 'Dz. Foam Practice Baseballs',
     'description': 'Dozen foam baseballs for indoor/youth practice',
     'price': {'base': '19.00', 'A': '17.10', 'B': '16.15', 'C': '15.20'},
     'cost': {'standard': '7.00', 'avg': '7.00', 'currency': 'USD'},
     'kind': 'sale'},

    # Gloves & gear
    {'ida': 'GLOVE-01', 'name': 'Wilson Fielders Glove 12"',
     'description': 'Full-grain leather, right-hand throw',
     'price': {'base': '43.99', 'A': '39.59', 'B': '37.39', 'C': '35.19'},
     'cost': {'standard': '11.00', 'avg': '11.00', 'currency': 'USD'},
     'kind': 'sale'},
    {'ida': 'GLOVE-02', 'name': 'Batting Gloves, Pair',
     'description': 'Synthetic leather batting gloves, adult sizes',
     'price': {'base': '15.99', 'A': '14.39', 'B': '13.59', 'C': '12.79'},
     'cost': {'standard': '5.00', 'avg': '5.00', 'currency': 'USD'},
     'kind': 'sale'},

    # Bags
    {'ida': 'BAG-01', 'name': 'Team Equipment Bag',
     'description': 'Oversized wheeled team equipment bag, holds 6 bats',
     'price': {'base': '79.00', 'A': '71.10', 'B': '67.15', 'C': '63.20'},
     'cost': {'standard': '32.00', 'avg': '32.00', 'currency': 'USD'},
     'kind': 'sale'},

    # Training
    {'ida': 'TRAIN-01', 'name': 'Spin-Right Spinner Pitching Aid',
     'description': 'Pitching training tool — teaches proper spin',
     'price': {'base': '21.95', 'A': '19.75', 'B': '18.65', 'C': '17.56'},
     'cost': {'standard': '9.00', 'avg': '9.00', 'currency': 'USD'},
     'kind': 'sale'},
    {'ida': 'SCREEN-01', 'name': '7x7 Baseball L-Screen with Net',
     'description': 'Protective L-screen, #36 pillowcase net, 8 bungees',
     'price': {'base': '200.00', 'A': '180.00', 'B': '170.00', 'C': '160.00'},
     'cost': {'standard': '85.00', 'avg': '85.00', 'currency': 'USD'},
     'kind': 'sale'},

    # Kit (BOM parent)
    {'ida': 'KIT-01', 'name': 'Little League Starter Kit',
     'description': 'Complete starter kit: bat, glove, batting gloves, dozen balls',
     'price': {'base': '69.99', 'A': '62.99', 'B': '59.49', 'C': '55.99'},
     'cost': {'standard': '26.78', 'avg': '26.78', 'currency': 'USD'},
     'kind': 'build'},
]

# BOM for the kit — references item idas
BOM_ENTRIES = [
    # parent_ida, child_ida, quantity
    ('KIT-01', 'BAT-03',   1),
    ('KIT-01', 'GLOVE-01', 1),
    ('KIT-01', 'GLOVE-02', 1),
    ('KIT-01', 'BALL-02',  1),
]

# ─── Customers ───────────────────────────────────────────────────────────
CUSTOMERS = [
    {'ida': 'CUST-01', 'company': 'Riverside Sports',
     'org_type': 'customer', 'price_level': 'wholesale', 'terms': 'N30'},
    {'ida': 'CUST-02', 'company': 'Metro Baseball Academy',
     'org_type': 'customer', 'price_level': 'retail', 'terms': 'N30'},
    {'ida': 'CUST-03', 'company': 'Eastside Little League',
     'org_type': 'customer', 'price_level': 'distributor', 'terms': 'N10'},
    {'ida': 'CUST-04', 'company': 'Diamond Pro Equipment',
     'org_type': 'customer', 'price_level': 'retail', 'terms': '2pct10N30'},
    {'ida': 'CUST-05', 'company': 'Lincoln High School Athletics',
     'org_type': 'customer', 'price_level': 'wholesale', 'terms': 'N30'},
]

# ─── Contacts (one per customer + 2 at vendor) ──────────────────────────
CONTACTS = [
    {'ida': 'CON-01', 'attention': 'Sarah Chen', 'email': 'sarah@riverside.example',
     'title': 'Buyer — Riverside Sports'},
    {'ida': 'CON-02', 'attention': 'Mike Rodriguez', 'email': 'mike@metroacademy.example',
     'title': 'Head Coach — Metro Baseball Academy'},
    {'ida': 'CON-03', 'attention': 'Karen Williams', 'email': 'karen@eastside-ll.example',
     'title': 'League President — Eastside Little League'},
    {'ida': 'CON-04', 'attention': 'Tom Baker', 'email': 'tom@diamondpro.example',
     'title': 'Purchasing — Diamond Pro Equipment'},
    {'ida': 'CON-05', 'attention': 'Pat Johnson', 'email': 'pat@lincolnhs.example',
     'title': 'Athletic Director — Lincoln High'},
    {'ida': 'CON-06', 'attention': 'Jim Douglas', 'email': 'jim@nbs.example',
     'title': 'Sales Rep — National Baseball Supply'},
    {'ida': 'CON-07', 'attention': 'Lisa Park', 'email': 'lisa@nbs.example',
     'title': 'Account Manager — National Baseball Supply'},
]

# ─── Vendor ──────────────────────────────────────────────────────────────
VENDOR = {
    'ida': 'VEND-01', 'company': 'National Baseball Supply',
    'org_type': 'vendor', 'terms': 'N30',
}

# ─── Default refs for demo records ───────────────────────────────────────
def _demo_refs():
    """Return refs dict tagged as demo-baseline for clean removal.

    Uses refs.demo_source (not refs.source) because refs.source is used by
    the line management service as a dict for transfer tracking (order_line_id,
    invoice_line_id). A string there causes AttributeError.
    """
    from common.models import default_refs
    refs = default_refs()
    refs['demo_source'] = DEMO_SOURCE
    return refs


TRANSACTION_CYCLES = [
    {
        'customer_ida': 'CUST-01',   # Acme Sporting Goods
        'contact_ida': 'CON-01',
        'ida_prefix': 'DEMO-A',
        'status': 'complete',        # fully paid
        'lines': [
            {'item_ida': 'BAT-01', 'qty': 6, 'price': Decimal('299.99')},
            {'item_ida': 'BALL-01', 'qty': 24, 'price': Decimal('59.99')},
            {'item_ida': 'GLOVE-01', 'qty': 6, 'price': Decimal('189.99')},
        ],
    },
    {
        'customer_ida': 'CUST-02',   # Riverside Sports
        'contact_ida': 'CON-02',
        'ida_prefix': 'DEMO-B',
        'status': 'released',        # invoiced, not yet paid
        'lines': [
            {'item_ida': 'BAT-02', 'qty': 12, 'price': Decimal('249.99')},
            {'item_ida': 'BAG-01', 'qty': 12, 'price': Decimal('44.99')},
        ],
    },
    {
        'customer_ida': 'CUST-03',   # Metro Baseball Academy
        'contact_ida': 'CON-03',
        'ida_prefix': 'DEMO-C',
        'status': 'planned',         # quote only, not yet ordered
        'lines': [
            {'item_ida': 'KIT-01', 'qty': 20, 'price': Decimal('449.99')},
            {'item_ida': 'BALL-02', 'qty': 48, 'price': Decimal('49.99')},
            {'item_ida': 'GLOVE-02', 'qty': 20, 'price': Decimal('129.99')},
        ],
    },
]


class Command(BaseCommand):
    help = 'Seed curated demo data: items, orgs, contacts, and 3 transaction cycles'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true',
                            help='Delete existing demo data and re-seed')

    def handle(self, *args, **options):
        data_set.require_disposable('write sample records, and with --force delete the earlier ones')
        if options.get('force'):
            self._delete_demo()

        items_created = self._seed_items()
        bom_created = self._seed_bom()
        orgs_created = self._seed_orgs()
        contacts_created = self._seed_contacts()
        cycles_created = self._seed_transaction_cycles()

        self.stdout.write(self.style.SUCCESS(
            f'\nDemo data: {items_created} items, {bom_created} BOM entries, '
            f'{orgs_created} orgs, {contacts_created} contacts, '
            f'{cycles_created} transaction cycles'))

    def _delete_demo(self):
        from apps.products.models.bill_of_material import BillOfMaterial
        from apps.transactions.models import (
            Quote, QuoteLine, Order, OrderLine,
            Invoice, InvoiceLine, Cash,
        )
        # Delete in dependency order — children before parents
        d_pay = Cash.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_il = InvoiceLine.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_inv = Invoice.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_ol = OrderLine.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_ord = Order.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_pl = QuoteLine.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_prop = Quote.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_bom = BillOfMaterial.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_item = Item.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_org = OrgBase.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        d_con = Contact.objects.filter(refs__demo_source=DEMO_SOURCE).delete()[0]
        self.stdout.write(
            f'Deleted demo data: {d_pay} cash_entries, {d_il+d_ol+d_pl} lines, '
            f'{d_inv} invoices, {d_ord} orders, {d_prop} quotes, '
            f'{d_bom} BOM, {d_item} items, {d_org} orgs, {d_con} contacts'
        )

    def _seed_items(self):
        created = 0
        for it in ITEMS:
            if Item.objects.filter(ida=it['ida']).exists():
                continue
            Item.objects.create(
                ida=it['ida'],
                name=it['name'],
                description=it.get('description', ''),
                price=it.get('price', {}),
                cost=it.get('cost', {}),
                gls=ITEM_GLS,
                kind=it.get('kind', 'sale'),
                is_active=True,
                refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
            )
            created += 1
        self.stdout.write(f'  Items: {created} created, {len(ITEMS) - created} already exist')
        return created

    def _seed_bom(self):
        created = 0
        for parent_ida, child_ida, qty in BOM_ENTRIES:
            parent = Item.objects.filter(ida=parent_ida).first()
            child = Item.objects.filter(ida=child_ida).first()
            if not parent or not child:
                self.stdout.write(self.style.WARNING(
                    f'  BOM skip: {parent_ida} <- {child_ida} (item not found)'))
                continue
            if BillOfMaterial.objects.filter(parent_item=parent, child_item=child).exists():
                continue
            BillOfMaterial.objects.create(
                parent_item=parent,
                child_item=child,
                parent_ida=parent.ida,
                child_ida=child.ida,
                parent_description=parent.name,
                child_description=child.name,
                quantity=Decimal(str(qty)),
                sequence=created + 1,
                is_active=True,
                refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
            )
            created += 1
        self.stdout.write(f'  BOM: {created} entries created')
        return created

    def _seed_orgs(self):
        created = 0
        # bulk_create: new orgs have no linked contacts yet, so OrgBase.save()'s
        # contact-company sync is wasted work.
        now_ms = int(timezone.now().timestamp() * 1000)
        orgs_to_create = []
        for c in [VENDOR] + list(CUSTOMERS):
            if not OrgBase.objects.filter(ida=c['ida']).exists():
                orgs_to_create.append(OrgBase(
                    **c, is_active=True, refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
                    uuid=_uuid.uuid4(), dt_created=now_ms, dt_modified=now_ms,
                ))
        if orgs_to_create:
            OrgBase.objects.bulk_create(orgs_to_create)
            created = len(orgs_to_create)
        self.stdout.write(f'  Orgs: {created} created (1 vendor + {len(CUSTOMERS)} customers)')
        return created

    def _seed_contacts(self):
        now_ms = int(timezone.now().timestamp() * 1000)
        contacts_to_create = []
        for c in CONTACTS:
            if not Contact.objects.filter(ida=c['ida']).exists():
                contacts_to_create.append(Contact(
                    **c, is_active=True, refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
                    uuid=_uuid.uuid4(), dt_created=now_ms, dt_modified=now_ms,
                ))
        created = 0
        if contacts_to_create:
            Contact.objects.bulk_create(contacts_to_create)
            created = len(contacts_to_create)
        self.stdout.write(f'  Contacts: {created} created')
        return created

    def _seed_transaction_cycles(self):
        """Create 3 transaction cycles showing different stages of commerce."""
        from apps.transactions.models import (
            Quote, QuoteLine, Order, OrderLine,
            Invoice, InvoiceLine, Cash,
        )
        created = 0
        now_ms = int(timezone.now().timestamp() * 1000)

        for cycle in TRANSACTION_CYCLES:
            prefix = cycle['ida_prefix']
            # Skip if already seeded
            if Quote.objects.filter(ida=f'{prefix}-PROP').exists():
                continue

            customer = OrgBase.objects.filter(ida=cycle['customer_ida']).first()
            contact = Contact.objects.filter(ida=cycle['contact_ida']).first()
            if not customer or not contact:
                self.stdout.write(self.style.WARNING(
                    f'  Cycle {prefix}: skip — customer or contact not found'))
                continue

            # Resolve items and compute totals
            line_data = []
            subtotal = Decimal('0')
            for ln in cycle['lines']:
                item = Item.objects.filter(ida=ln['item_ida']).first()
                if not item:
                    continue
                extended = ln['price'] * ln['qty']
                subtotal += extended
                line_data.append({
                    'item': item, 'qty': ln['qty'],
                    'price': ln['price'], 'extended': extended,
                })

            totals = {
                'amount': float(subtotal), 'discount': 0,
                'taxable': float(subtotal), 'tax': 0,
                'shipping': 0, 'other': 0, 'total': float(subtotal),
                'cost': 0, 'margin': float(subtotal), 'margin_pc': 100,
                'received': 0, 'balance': float(subtotal),
            }

            def _make_line_kwargs(ld, seq):
                """Build JSON envelope fields for a transaction line."""
                return {
                    'item': {
                        'item_id': ld['item'].pk,
                        'ida_item': ld['item'].ida,
                        'description': ld['item'].name,
                        'line_number': seq,
                    },
                    'quantity': {'staged': float(ld['qty']), 'active': float(ld['qty'])},
                    'price': {'unit': float(ld['price']), 'amount': float(ld['extended'])},
                    'cost': {'unit': 0, 'extended': 0},
                    'refs': _demo_refs(),
                }

            # 1. Quote (always created)
            quote = Quote.objects.create(
                ida=f'{prefix}-PROP', status='complete',
                customer=customer, contact=contact,
                attention=contact.attention,
                totals=totals, refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
                dt_created=now_ms, dt_modified=now_ms,
            )
            for i, ld in enumerate(line_data):
                QuoteLine.objects.create(
                    quote=quote,
                    **_make_line_kwargs(ld, (i + 1) * 10),
                )
            self.stdout.write(f'  {prefix}: quote {quote.ida}')

            if cycle['status'] == 'planned':
                created += 1
                continue

            # 2. Order (if status >= released)
            order = Order.objects.create(
                ida=f'{prefix}-ORD', status='complete',
                customer=customer, contact=contact,
                attention=contact.attention,
                totals=totals, refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
                dt_created=now_ms, dt_modified=now_ms,
            )
            for i, ld in enumerate(line_data):
                OrderLine.objects.create(
                    order=order,
                    **_make_line_kwargs(ld, (i + 1) * 10),
                )
            self.stdout.write(f'  {prefix}: order {order.ida}')

            # 3. Invoice
            inv_status = 'complete' if cycle['status'] == 'complete' else 'released'
            invoice = Invoice.objects.create(
                ida=f'{prefix}-INV', status=inv_status,
                customer=customer, contact=contact,
                attention=contact.attention,
                refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,               # totals: computed from the lines, which
                                                  # also builds the ledger (Fable, fix #2)
                dt_created=now_ms, dt_modified=now_ms,
            )
            for i, ld in enumerate(line_data):
                InvoiceLine.objects.create(
                    invoice=invoice,
                    **_make_line_kwargs(ld, (i + 1) * 10),
                )
            self.stdout.write(f'  {prefix}: invoice {invoice.ida} ({inv_status})')

            # 4. Cash (only for complete cycles): real money, applied — the invoice reads paid
            #    because an application says so, never because its totals claim it (fix #2).
            if cycle['status'] == 'complete':
                from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
                from apps.transactions.services.pricing.totals_compute import recalculate_totals
                recalculate_totals(invoice.pk, 'invoice')
                invoice.refresh_from_db()
                paid = Decimal(str((invoice.totals or {}).get('total') or subtotal))
                cash = Cash.objects.create(
                    ida=f'{prefix}-PAY',
                    status='complete',
                    type='cash-in',
                    parent_id=invoice.pk,
                    parent_model='invoice',
                    invoice=invoice,
                    customer=customer,
                    contact_id=contact.pk,
                    amount=paid,
                    refs=_demo_refs(), security_level=NEW_RECORD_LEVEL,
                    dt_created=now_ms, dt_modified=now_ms,
                )
                apply_cash_to_invoice(cash.pk, invoice.pk, paid, reason='demo cycle paid')
                self.stdout.write(f'  {prefix}: cash ${paid}, applied')

            created += 1

        self.stdout.write(f'  Transaction cycles: {created} created')
        return created
