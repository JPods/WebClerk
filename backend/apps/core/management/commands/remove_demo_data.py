"""
remove_demo_data — Remove all demo data tagged with refs.demo_source="demo-baseline".

Usage:
    python manage.py remove_demo_data                     # remove demo data
    python manage.py remove_demo_data --dry-run            # show what would be deleted
    python manage.py remove_demo_data --source custom-tag  # remove by custom source tag

Runs only on data declared demo, training or dev (services/data_set.py).

Settings are NEVER removed — they are system infrastructure.
Only data records (contacts, orgs, items, transactions, etc.) are deleted.
When no demo row of any source is left, the demo mark comes off the company profile in the same
transaction (core/services/data_set.py): what is entered from then on is a real company's.

Uses raw SQL to bypass post_save/post_delete signals that trigger
inventory pending, Alice LLM calls, and other side effects.
Deletion order respects foreign key dependencies (children first).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.core.services import data_set
from apps.core.services.demo_bundle import demo_tables_children_first


# Demo-data tables come from apps/core/services/demo_bundle.py (one source of truth).
# Both loaders tag records refs.demo_source=<tag> (a Pending has no refs: config.demo_source); refs.source stays the record's lineage.
TAG_MATCH = "refs->>'demo_source' = %s"

# Tables referencing demo records via FK (not directly tagged).
# Delete these by FK reference before deleting their parents.
# Order matters: delete deepest dependents first.
FK_CLEANUP = [
    # Invoice dependents
    ('ledger', 'invoice_id', 'invoices'),
    # Org dependents (ledger also refs orgs)
    ('ledger', 'org_id', 'orgs_orgbase'),
    ('erosion', 'org_id', 'orgs_orgbase'),
    # Contact dependents
    ('emails', 'contact_id', 'contacts'),
    ('phones', 'contact_id', 'contacts'),
    ('domains', 'contact_id', 'contacts'),
    ('locations', 'contact_id', 'contacts'),
    ('touches', 'contact_id', 'contacts'),
    ('statement_lines', 'contact_id', 'contacts'),
    ('alice_observations', 'contact_id', 'contacts'),
    ('erosion', 'contact_id', 'contacts'),
    # Item dependents
    ('products_itemxref', 'item_id', 'products_item'),
    ('products_siteinventory', 'item_id', 'products_item'),
    ('products_inventorymovement', 'item_id', 'products_item'),
    ('products_catalogline', 'item_id', 'products_item'),
    ('products_itemusage', 'item_id', 'products_item'),
    ('products_service', 'item_id', 'products_item'),
    ('products_variant', 'item_id', 'products_item'),
    ('products_specification', 'item_id', 'products_item'),
]

# What a person made on a sample item: a unit has its own life and a layer is their stock, so
# neither goes with the item. One without the bundle's tag stops the removal.
# (table, what it is called). Serial.item_id is a plain number: no foreign key would stop it.
KEPT_ON_ITEMS = [('products_serial', 'serial'), ('products_inventorylayer', 'stock layer')]

# A ledger row names its record by parent_id and model_name, with no foreign key; raw SQL fires no
# receiver (cash_door._on_record_deleted), so they are removed here.
LEDGER_PARENTS = [('cash', 'transactions_cash'), ('invoice', 'invoices'), ('receipt', 'receipt')]


class Command(BaseCommand):
    help = 'Remove all demo data tagged with refs.demo_source="demo-baseline"'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Show what would be deleted without deleting')
        parser.add_argument('--source', type=str, default='demo-baseline',
                            help='Value of refs.demo_source to match (default: demo-baseline)')
        parser.add_argument('--json', action='store_true',
                            help='Output results as JSON')

    def handle(self, *args, **options):
        data_set.require_disposable('delete the sample records')
        source = options['source']
        dry_run = options['dry_run']
        results = {}
        total = 0
        mark_cleared = False
        cursor = connection.cursor()

        def table_exists(name):
            cursor.execute("SELECT to_regclass(%s)", [name])
            return cursor.fetchone()[0] is not None

        with transaction.atomic():
            blocked = []
            for table, called in KEPT_ON_ITEMS:
                cursor.execute(
                    f"SELECT id FROM {table} WHERE item_id IN (SELECT id FROM products_item WHERE {TAG_MATCH}) "
                    f"AND COALESCE(refs->>'demo_source', '') <> %s ORDER BY id", [source, source])
                ids = [row[0] for row in cursor.fetchall()]
                if ids:
                    shown = ', '.join(map(str, ids[:10])) + (f' and {len(ids) - 10} more' if len(ids) > 10 else '')
                    blocked.append(f'{called} {shown}')
            if blocked:
                raise CommandError(
                    f"Nothing removed. These were made here on items of '{source}', not loaded with it: "
                    f"{'; '.join(blocked)}. Delete them first, or keep the data.")

            # First, clean up FK-referenced records that aren't directly tagged.
            cleanup = [(child, parent, f"{fk_col} IN (SELECT id FROM {parent} WHERE {TAG_MATCH})")
                       for child, fk_col, parent in FK_CLEANUP]
            cleanup += [('ledger', parent, f"model_name = '{model}' AND parent_id IN "
                                           f"(SELECT id FROM {parent} WHERE {TAG_MATCH})")
                        for model, parent in LEDGER_PARENTS]
            for child_table, parent_table, where in cleanup:
                if not (table_exists(child_table) and table_exists(parent_table)):
                    continue
                cursor.execute(f"SELECT COUNT(*) FROM {child_table} WHERE {where}", [source])
                count = cursor.fetchone()[0]
                if not dry_run and count > 0:
                    cursor.execute(f"DELETE FROM {child_table} WHERE {where}", [source])
                if count > 0:
                    action = "would delete" if dry_run else "deleted"
                    self.stdout.write(f"  {child_table}: {action} {count} (FK cleanup)")
                    total += count

            # Then delete directly tagged records, children first
            for table, tag_column in demo_tables_children_first():
                if not table_exists(table):
                    continue
                tagged = f"{tag_column}->>'demo_source' = %s"
                cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE {tagged}", [source])
                count = cursor.fetchone()[0]
                if not dry_run and count > 0:
                    cursor.execute(f"DELETE FROM {table} WHERE {tagged}", [source])
                results[table] = count
                total += count
                if count > 0:
                    action = "would delete" if dry_run else "deleted"
                    self.stdout.write(f"  {table}: {action} {count}")

            if not dry_run and not self._demo_rows_left(cursor, table_exists):
                mark_cleared = data_set.clear_demo_mark()

        if options.get('json'):
            import json
            self.stdout.write(json.dumps({
                'action': 'dry_run' if dry_run else 'deleted',
                'source': source,
                'counts': results,
                'total': total,
                'demo_mark_cleared': mark_cleared,
            }, indent=2))
        else:
            action = "Would delete" if dry_run else "Deleted"
            style = self.style.WARNING if dry_run else self.style.SUCCESS
            self.stdout.write(style(
                f"\n{action} {total} demo records (source={source})"
            ))
            self.stdout.write("\nNo Setting was removed (they are system infrastructure).")
            if mark_cleared:
                self.stdout.write(self.style.WARNING(
                    'This database is no longer marked demo, so its data is treated as live. For a real company '
                    "set DATA_SET_KIND=live and DEBUG=False in backend/.env and VITE_DATA_SET_KIND='live' in "
                    'frontend/.env.local, then restart: no email is sent until .env says so too. To load demo '
                    'data here again, run mark_data_set demo --apply after it.'))

    @staticmethod
    def _demo_rows_left(cursor, table_exists) -> bool:
        """Is a row of any demo dataset still here, whatever its source tag?"""
        for table, tag_column in demo_tables_children_first():
            if table_exists(table):
                cursor.execute(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE COALESCE({tag_column}->>'demo_source', '') <> '')")
                if cursor.fetchone()[0]:
                    return True
        return False
