"""
load_demo_data — Import a demo bundle (Settings + sample data) into this database.

Usage:
    python manage.py load_demo_data                          # from demo-bundle.json
    python manage.py load_demo_data --input /tmp/db.json     # custom path
    python manage.py load_demo_data --dry-run                # show what would change
    python manage.py load_demo_data --data-only              # skip settings, load data only
    python manage.py load_demo_data --settings-only          # load settings only, skip data

All non-Setting records are tagged refs.demo_source="demo-baseline" so they
can be cleanly removed later via remove_demo_data.

FK resolution: every record in the bundle carries its uuid and the original
source-database PK (id). As each model is imported, we build a uuid→new_pk
array. When importing a record with an FK (e.g. customer_id), we find the
uuid that had that old PK in the bundle and look up its new PK.

Settings are never removed — they are system infrastructure.
"""
import json
from pathlib import Path

from django.core.management.base import BaseCommand

from apps.core.services.access import NEW_RECORD_LEVEL


# Import order matters — dependencies first
MODEL_REGISTRY = [
    ('contact', 'apps.core.models.contact', 'Contact'),
    ('org', 'apps.orgs.models', 'OrgBase'),
    ('item', 'apps.products.models', 'Item'),
    ('bill_of_material', 'apps.products.models.bill_of_material', 'BillOfMaterial'),
    ('quote', 'apps.transactions.models', 'Quote'),
    ('quote_line', 'apps.transactions.models', 'QuoteLine'),
    ('order', 'apps.transactions.models', 'Order'),
    ('order_line', 'apps.transactions.models', 'OrderLine'),
    ('invoice', 'apps.transactions.models', 'Invoice'),
    ('invoice_line', 'apps.transactions.models', 'InvoiceLine'),
    ('cash', 'apps.transactions.models', 'Cash'),
    ('gl_journal', 'apps.accounts.models', 'GlJournal'),
]

# Fields that are auto-generated or not portable — skip on import
SKIP_ON_IMPORT = {'id', '_state', '_pydantic_cache'}

# FK fields that reference other demo records.
# Maps (model_key, fk_field) → model_key of the referenced table.
# During import, old PKs are remapped to new PKs via the uuid array.
FK_FIELDS = {
    ('quote', 'customer_id'): 'org',
    ('quote', 'vendor_id'): 'org',
    ('quote', 'manufacturer_id'): 'org',
    ('quote', 'contact_id'): 'contact',
    ('order', 'customer_id'): 'org',
    ('order', 'vendor_id'): 'org',
    ('order', 'manufacturer_id'): 'org',
    ('order', 'contact_id'): 'contact',
    ('order', 'parent_id'): 'quote',
    ('invoice', 'customer_id'): 'org',
    ('invoice', 'vendor_id'): 'org',
    ('invoice', 'manufacturer_id'): 'org',
    ('invoice', 'contact_id'): 'contact',
    ('invoice', 'parent_id'): 'order',
    ('cash', 'customer_id'): 'org',
    ('cash', 'vendor_id'): 'org',
    ('cash', 'contact_id'): 'contact',
    ('cash', 'invoice_id'): 'invoice',
    ('quote_line', 'quote_id'): 'quote',
    ('quote_line', 'item_fk_id'): 'item',
    ('order_line', 'order_id'): 'order',
    ('order_line', 'item_fk_id'): 'item',
    ('invoice_line', 'invoice_id'): 'invoice',
    ('invoice_line', 'item_fk_id'): 'item',
    ('bill_of_material', 'parent_item_id'): 'item',
    ('bill_of_material', 'child_item_id'): 'item',
}


def _settle_line_levels(Model, uuids):
    """bulk_create skips the line's save, and a bundle packed before 2026-12-20 holds lines at 0: the
    loaded lines take their document's level here. Other models: nothing to do."""
    from apps.transactions.models.base_line_model import BaseLineCore
    if issubclass(Model, BaseLineCore):
        from apps.transactions.services.line_level import give_document_level
        give_document_level(Model.objects.filter(uuid__in=uuids))


class Command(BaseCommand):
    help = 'Load a demo bundle (Settings + sample data) into the database'

    def add_arguments(self, parser):
        parser.add_argument(
            '--input', type=str, default='demo-bundle.json',
            help='Input file path (default: demo-bundle.json)',
        )
        parser.add_argument('--dry-run', action='store_true',
                            help='Show what would be imported without writing')
        parser.add_argument('--data-only', action='store_true',
                            help='Skip settings, load data only')
        parser.add_argument('--settings-only', action='store_true',
                            help='Load settings only, skip data')
        parser.add_argument('--preserve-ids', action='store_true',
                            help='Keep original primary keys (bundles packed with --all; target tables must not '
                                 'already use those ids). Chosen automatically for mode=preserve_ids bundles.')

    def handle(self, *args, **options):
        input_path = Path(options['input'])
        if not input_path.exists():
            self.stderr.write(self.style.ERROR(f"File not found: {input_path}"))
            return

        with open(input_path) as f:
            bundle = json.load(f)

        data = bundle.get('data') or {}
        preserved = options.get('preserve_ids') or bundle.get('mode') == 'preserve_ids'
        labels = (bundle.get('models') or list(data)) if preserved else list(data)
        if not options.get('settings_only'):
            self._refuse_what_no_bundle_carries(data, labels, preserved)      # before the settings are written too
            if preserved:
                self._refuse_a_half_loaded_bundle(data, labels)

        demo_source = bundle.get('demo_source_tag', 'demo-baseline')
        self.stdout.write(f"\nBundle: {bundle.get('source', '?')}")
        self.stdout.write(f"Exported: {bundle.get('dt_exported', '?')}")
        self.stdout.write(f"Demo source tag: {demo_source}")

        # ── Settings ───────────────────────────────────────────────────
        if not options.get('data_only'):
            settings_records = bundle.get('settings', [])
            if options['dry_run']:
                self.stdout.write(f"\nSettings: {len(settings_records)} would be imported")
            else:
                from apps.core.services import bundle_import
                result = bundle_import.run('settings', {'settings': settings_records},
                                           source='demo bundle', load='settings')
                self.stdout.write(
                    f"\nSettings: {result['created']} created, "
                    f"{result['updated']} updated"
                )
                if result['errors']:
                    for e in result['errors']:
                        self.stderr.write(self.style.ERROR(f"  {e}"))

        # ── Data ───────────────────────────────────────────────────────
        if not options.get('settings_only'):
            if preserved:
                self._load_preserved(data, labels, demo_source, dry_run=options['dry_run'])
            else:
                self._load_data(data, demo_source, dry_run=options['dry_run'])
            if not options['dry_run']:
                # The records came in outside the door: every source_name they hold gets its
                # campaign (Bill, 2026-11-28: the active campaigns are the source_name list).
                from apps.support.services import campaigns
                made = campaigns.cover_stored_values()
                self.stdout.write(f"Campaigns: {len(made)} made for source_name values the data holds")

    @staticmethod
    def _refuse_what_no_bundle_carries(data, labels, preserved):
        """The file is a door: what it names is checked before anything is written.

        It may name only the models a bundle is packed from, and every one it holds; every key of a
        row is a column; and no row is a way in: no superuser, no staff tick-box, no usable
        password, no other secret column. One CommandError names all that is wrong (first 20).
        Both routes ask it: the file says which one it takes. The by-uuid route names its models by
        MODEL_REGISTRY's keys."""
        from django.apps import apps
        from django.contrib.auth.hashers import is_password_usable
        from django.core.management.base import CommandError
        from importlib import import_module
        from apps.core.services.demo_bundle import OPERATIONS_BUNDLE_MODELS, belongs_in_a_bundle
        from apps.core.services.secret_columns import withheld_columns

        if preserved:
            models = {label: apps.get_model(label) for label in OPERATIONS_BUNDLE_MODELS}
        else:
            models = {key: getattr(import_module(module), name) for key, module, name in MODEL_REGISTRY}
        wrong = [f'{label}: no bundle carries this model' for label in labels if label not in models]
        wrong += [f"{label}: in data but not in the bundle's list of models" for label in data if label not in labels]
        for label in labels:
            Model = models.get(label)
            if Model is None:
                continue
            columns = {f.attname for f in Model._meta.concrete_fields}
            secret = withheld_columns(Model)
            for row in data.get(label) or []:
                name = f"{label} {row.get('id')}"
                unknown = sorted(set(row) - columns)
                if unknown:
                    wrong.append(f"{name}: not a column: {', '.join(unknown)}")
                if Model._meta.label == 'core.Contact':
                    wrong += [f'{name}: {box} is given on this installation, never by a file'
                              for box in ('is_superuser', 'is_staff') if row.get(box)]
                if Model._meta.label == 'core.Pending':
                    try:
                        kept = belongs_in_a_bundle(row.get('purpose'), row.get('dt_processed'), row.get('changes'))
                    except ValueError:
                        kept = False
                    if not kept:
                        wrong.append(f"{name}: {row.get('purpose') or 'no purpose'} is work to do, not history")
                for column in sorted(secret & set(row)):
                    value = row[column]
                    if column == 'password' and (not value or not is_password_usable(value)):
                        continue
                    if value:
                        wrong.append(f'{name}: {column} is a secret, which no bundle carries')
        if wrong:
            more = f' (and {len(wrong) - 20} more)' if len(wrong) > 20 else ''
            raise CommandError('Nothing loaded. ' + '; '.join(wrong[:20]) + more)

    @staticmethod
    def _what_this_installation_lacks(Model, rows):
        """(the rows to load, {the file's id: this database's id}) of an infrastructure model.

        install.sh gives a new database its terms, chart, reports and carrier templates, and the
        documents name them by ida, so a row whose ida is here already is this installation's own to
        keep. A row it lacks is loaded, under another number where its own is taken."""
        here = {str(u): pk for pk, u in Model.objects.values_list('pk', 'uuid')}
        named = {ida.lower(): pk for pk, ida in Model.objects.exclude(ida__isnull=True).exclude(ida='')
                 .order_by('-pk').values_list('pk', 'ida')}
        taken = set(here.values())
        free = max([*taken, *(row['id'] for row in rows)], default=0) + 1
        lacking, ids = [], {}
        for row in rows:
            known = here.get(str(row.get('uuid'))) or named.get(str(row.get('ida') or '').lower())
            if known is None:
                known = row['id']
                if known in taken:
                    known, free = free, free + 1
                lacking.append({**row, 'id': known})
            ids[row['id']] = known
        return lacking, ids

    @staticmethod
    def _refuse_a_half_loaded_bundle(data, labels):
        """All of the bundle's records are here (nothing to do) or none are. Some means a person has
        deleted or added to them since; filling the gaps would undo that, and the ledger with it.
        Infrastructure (terms, accounts, reports) is not counted: an installation has its own."""
        from django.apps import apps
        from django.core.management.base import CommandError
        from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS
        here, missing = 0, []
        for label in labels:
            if label in INFRASTRUCTURE_MODELS or not data.get(label):
                continue
            uuids = {str(row.get('uuid')): row.get('id') for row in data[label]}
            found = {str(u) for u in apps.get_model(label).objects.filter(uuid__in=[u for u in uuids if u != 'None'])
                     .values_list('uuid', flat=True)}
            here += len(found)
            missing += [f'{label} {pk}' for key, pk in uuids.items() if key not in found]
        if here and missing:
            more = f' and {len(missing) - 10} more' if len(missing) > 10 else ''
            raise CommandError(
                f"Nothing loaded. {here} of this bundle's records are here and {len(missing)} are not: "
                f"{', '.join(missing[:10])}{more}. Remove the dataset (remove_demo_data --source <its tag>), "
                f"then load it whole.")

    @staticmethod
    def _echo_ledgers(loaded):
        """The ledger rows and balances of the documents just loaded, made from them by the functions
        a save uses, document by document: another record of the same org is not touched."""
        from django.core.management.base import CommandError
        from apps.accounts.services.chart import UndefinedAccountError
        from apps.accounts.services.ledger_balance import update_org_balances, write_cash_ledger
        from apps.accounts.services.terms_ledger import apply_terms_for_invoice, apply_terms_for_payable
        from apps.orgs.models import OrgBase
        from apps.transactions.models import Cash, Invoice, Receipt

        orgs, refused = set(), []
        for Model, echo in ((Invoice, lambda d: apply_terms_for_invoice(d, replace=True)),
                            (Receipt, apply_terms_for_payable), (Cash, write_cash_ledger)):
            for document in Model.objects.filter(pk__in=loaded.get(Model, [])).order_by('pk'):
                try:
                    echo(document)
                except ValueError as e:                      # terms that name no Term
                    refused.append(f'{Model.__name__} {document.pk}: {e}')
                except UndefinedAccountError as e:           # the same for every document: say it once
                    raise CommandError(f'Nothing loaded: this database has no posting roles yet. Fill it first '
                                       f'(unpack_init_bundle), then load. {e}') from e
                orgs |= {getattr(document, 'customer_id', None), getattr(document, 'vendor_id', None)}
                if Model is Cash and document.invoice_id and not document.customer_id:
                    orgs.add(document.invoice.customer_id)
        if refused:
            more = f' (and {len(refused) - 20} more)' if len(refused) > 20 else ''
            raise CommandError('Nothing loaded: no ledger can be made. ' + '; '.join(refused[:20]) + more)
        for org in OrgBase.objects.filter(pk__in=orgs - {None}).order_by('pk'):
            update_org_balances(org)

    def _load_preserved(self, data, labels, demo_source, dry_run=False):
        """Load rows with their original primary keys so every FK and JSON id stays valid.

        Existing rows with the same uuid are skipped. An id already used by a different
        record is a conflict: nothing is written (fail fast, whole load is atomic).
        """
        from django.apps import apps
        from django.core.management.base import CommandError
        from django.core.management.color import no_style
        from django.db import connection, transaction
        from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS, tag_column

        loaded_models = []
        ours = {}                            # infrastructure Model → {the file's id: this database's id}
        loaded = {}                          # Model → the ids this load wrote
        total = 0
        with transaction.atomic():
            for label in labels:
                rows = data.get(label) or []
                if not rows:
                    continue
                Model = apps.get_model(label)
                columns = {f.attname for f in Model._meta.concrete_fields}
                sent = len(rows)
                if label in INFRASTRUCTURE_MODELS:
                    rows, ours[Model] = self._what_this_installation_lacks(Model, rows)
                ids = [r['id'] for r in rows]
                uuids = [r['uuid'] for r in rows if r.get('uuid')]
                existing_uuids = {str(u) for u in Model.objects.filter(uuid__in=uuids).values_list('uuid', flat=True)}
                taken_ids = set(Model.objects.filter(pk__in=ids).exclude(uuid__in=uuids).values_list('pk', flat=True))
                if taken_ids:
                    raise CommandError(
                        f"{label}: ids {sorted(taken_ids)[:10]} are used by other records. "
                        f"Load into an empty database, or omit --preserve-ids to remap by uuid."
                    )
                objs = []
                for row in rows:
                    if str(row.get('uuid')) in existing_uuids:
                        continue
                    values = dict(row)
                    for f in Model._meta.concrete_fields:
                        if f.is_relation and f.related_model in ours and values.get(f.attname):
                            values[f.attname] = ours[f.related_model].get(values[f.attname], values[f.attname])
                    if 'security_level' in columns and label not in INFRASTRUCTURE_MODELS:
                        values.setdefault('security_level', NEW_RECORD_LEVEL)
                    if label not in INFRASTRUCTURE_MODELS:
                        tag = tag_column(Model)
                        values[tag] = {**(values.get(tag) or {}), 'demo_source': demo_source}
                    objs.append(Model(**values))
                if not dry_run and objs:
                    Model.objects.bulk_create(objs, batch_size=500)
                    _settle_line_levels(Model, [obj.uuid for obj in objs])
                loaded_models.append(Model)
                loaded[Model] = [obj.pk for obj in objs]
                total += len(objs)
                self.stdout.write(f"  {label}: {len(objs)} {'would load' if dry_run else 'loaded'}, "
                                  f"{sent - len(objs)} already present")
            if dry_run:
                transaction.set_rollback(True)
            else:
                with connection.cursor() as cursor:
                    for sql in connection.ops.sequence_reset_sql(no_style(), loaded_models):
                        cursor.execute(sql)
                self._echo_ledgers(loaded)
        self.stdout.write(self.style.SUCCESS(f"\nData: {total} records {'would load' if dry_run else 'loaded'} (ids preserved)"))

    def _load_data(self, data, demo_source, dry_run=False):
        """Load demo data records, tagging each with refs.demo_source.

        Builds a uuid→new_pk array per model as records are imported.
        FK fields on later models are remapped using this array.
        """
        from importlib import import_module

        total_created = 0
        total_skipped = 0

        # The array: model_key → {old_pk: new_pk}
        # Built from uuid: old record has uuid+old_id, new record gets uuid+new_id
        pk_map = {}

        # Also build old_pk→uuid from bundle data so we can look up by old FK value
        # model_key → {old_pk: uuid}
        old_pk_to_uuid = {}
        for key, _, _ in MODEL_REGISTRY:
            records = data.get(key, [])
            mapping = {}
            for rec in records:
                old_id = rec.get('id')
                uuid_val = rec.get('uuid')
                if old_id and uuid_val:
                    mapping[int(old_id)] = str(uuid_val)
            old_pk_to_uuid[key] = mapping

        for key, module_path, class_name in MODEL_REGISTRY:
            records = data.get(key, [])
            if not records:
                continue

            mod = import_module(module_path)
            Model = getattr(mod, class_name)

            if dry_run:
                self.stdout.write(f"  {key}: {len(records)} would be loaded")
                continue

            created, skipped = self._import_model_records(
                Model, records, demo_source, key, pk_map, old_pk_to_uuid,
            )
            total_created += created
            total_skipped += skipped
            self.stdout.write(f"  {key}: {created} created, {skipped} skipped")

        if not dry_run:
            self.stdout.write(self.style.SUCCESS(
                f"\nData: {total_created} created, {total_skipped} skipped"
            ))

    def _remap_fk(self, key, field_name, old_value, pk_map, old_pk_to_uuid):
        """Resolve an FK field from old PK to new PK via uuid array.

        Returns the new PK, or None if not resolvable.
        """
        ref_model = FK_FIELDS.get((key, field_name))
        if not ref_model or not old_value:
            return old_value

        old_pk = int(old_value)

        # Step 1: find the uuid that had this old PK in the bundle
        uuid_val = old_pk_to_uuid.get(ref_model, {}).get(old_pk)
        if not uuid_val:
            return None  # referenced record wasn't in the bundle

        # Step 2: find the new PK for that uuid in the receiving database
        new_pk = pk_map.get(ref_model, {}).get(uuid_val)
        if not new_pk:
            return None  # referenced record wasn't imported (or failed)

        return new_pk

    def _import_model_records(self, Model, records, demo_source, key,
                              pk_map, old_pk_to_uuid):
        """Import records for a single model using bulk_create.

        Uses bulk_create to bypass post_save signals (inventory pending,
        contact linking, Alice LLM calls) that can hang or fail on demo data.

        After import, populates pk_map[key] = {uuid: new_pk} for FK resolution.
        """
        import uuid as _uuid
        from django.utils import timezone

        now_ms = int(timezone.now().timestamp() * 1000)
        objects_to_create = []
        uuid_list = []  # track uuids in creation order
        skipped = 0

        # Get concrete field names (skip M2M, reverse FK, auto PK)
        model_field_names = {f.attname for f in Model._meta.get_fields()
                             if hasattr(f, 'attname')
                             and not getattr(f, 'many_to_many', False)}

        # Which FK fields on this model need remapping?
        fk_fields_for_model = {
            field_name for (mk, field_name) in FK_FIELDS if mk == key
        }

        for rec in records:
            uuid_val = rec.get('uuid')
            if not uuid_val:
                skipped += 1
                continue

            # Skip if already exists
            if Model.objects.filter(uuid=uuid_val).exists():
                skipped += 1
                continue

            # Build field dict
            fields = {}
            for field_name, value in rec.items():
                if field_name in SKIP_ON_IMPORT:
                    continue

                # Remap FK fields to new PKs
                if field_name in fk_fields_for_model and value:
                    new_pk = self._remap_fk(
                        key, field_name, value, pk_map, old_pk_to_uuid,
                    )
                    fields[field_name] = new_pk
                else:
                    fields[field_name] = value

            # Ensure uuid and timestamps
            fields['uuid'] = uuid_val
            fields.setdefault('dt_created', now_ms)
            fields.setdefault('dt_modified', now_ms)
            if 'security_level' in model_field_names:
                fields.setdefault('security_level', NEW_RECORD_LEVEL)

            # Tag with demo source for clean removal
            if 'refs' in model_field_names:
                refs = fields.get('refs') or {}
                if not isinstance(refs, dict):
                    refs = {}
                refs['demo_source'] = demo_source
                fields['refs'] = refs

            try:
                objects_to_create.append(Model(**fields))
                uuid_list.append(str(uuid_val))
            except Exception as e:
                self.stderr.write(self.style.ERROR(
                    f"  ERROR {key} uuid={uuid_val}: {e}"
                ))

        created = 0
        if objects_to_create:
            try:
                Model.objects.bulk_create(objects_to_create)
                created = len(objects_to_create)
            except Exception as e:
                self.stderr.write(self.style.ERROR(
                    f"  BULK ERROR {key}: {e}"
                ))
                # Fall back to one-at-a-time
                for obj in objects_to_create:
                    try:
                        Model.objects.bulk_create([obj])
                        created += 1
                    except Exception as e2:
                        self.stderr.write(self.style.ERROR(
                            f"  ERROR {key} ida={getattr(obj, 'ida', '?')}: {e2}"
                        ))

        # Build pk_map for this model: uuid → new PK
        # Query the DB for all records we just created by uuid
        if uuid_list:
            pk_map[key] = {}
            for uuid_val, new_pk in (
                Model.objects.filter(uuid__in=uuid_list)
                .values_list('uuid', 'pk')
            ):
                pk_map[key][str(uuid_val)] = new_pk
            _settle_line_levels(Model, uuid_list)

        return created, skipped
