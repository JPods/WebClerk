"""
seed_model_definitions — One Setting record per model (purpose='wc:model').

Consolidates field_access, enrichment_panels, detail_layout,
workbench_fields and db_defaults into a single config per model.

Usage:
    python manage.py seed_model_definitions
    python manage.py seed_model_definitions --force     # rebuild existing; see below
    python manage.py seed_model_definitions --dry-run   # report only
    python manage.py seed_model_definitions --model order  # one model only

Config structure:
    {
        "access":       { roles, query_scope, publish },
        "behaviors":    { field_name: { type, action, ... }, ... },
        "field_groups":  [ { key, label, fields }, ... ],
        "selectlists": { field: [ {value, label}, ... ] },   (purpose: the door enforces it)
        "enrichment":   { panels: [ ... ] },
        "layout":       { list, column, detail, form, panel, card, tabs }  (apps/core/layouts)
        "searches":     [],
        "defaults":     { fields: {…}, formatting: {currency, locale, date_format, number_precision} },
    }

--force rebuilds what code decides (behaviors, field groups) and keeps what a company decided: its
access (only leaves the 'all' set lacks are added), its layout, its field defaults and switches
(only the shipped ones it lacks are added: services/defaults.py), its select lists and list order, and every key or behavior the seed builds nothing for (help, access.publish, a
comments.* behavior). It once replaced access with the default, and five employee roles lost
actions and contacts on wc_demo (2026-12-19). For a field a role cannot read, use grow_access_leaves.

Salvage strategy: reads existing records for each sub-purpose and merges
their config into the combined structure. Auto-generates what's missing.
"""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from apps.core import layouts
from apps.core.services.defaults import shipped_defaults
from apps.core.models.setting import Setting
from apps.core.services import list_order
from apps.core.constants.model_registry import MODEL_REGISTRY, get_model_meta
from apps.support.services.campaigns import statuses as campaign_statuses
from apps.core.services.field_behaviors import (
    get_field_behaviors, get_field_groups, get_model_field_map, SEED_PURPOSES, SEED_STATUSES, USER_DEFINED_PURPOSE,
)


# ─── Access section (roles, query_scope, publish) ────────────────────────

COST_FIELDS = {
    'cost', 'margin', 'margin_pct', 'margin_velocity',
    'annual_turns', 'margin_floor',
}
PRICE_FIELDS = {'price', 'sell', 'price_level', 'universal_pct'}

OVERRIDES = {
    'customer': {
        'customer': {'edit': ['email', 'phone', 'attention', 'address_full']},
    },
    'vendor': {
        'vendor': {'edit': ['email', 'phone', 'attention', 'address_full']},
    },
    'item': {
        'customer': {'view': ['id', 'ida', 'name', 'description', 'sku', 'kind', 'uom', 'status']},
        'vendor': {'view': ['id', 'ida', 'name', 'description', 'sku', 'kind', 'uom', 'status', 'availability']},
    },
    'setting': {
        'customer': {'view': []},
        'vendor': {'view': []},
        'sales': {'view': [], 'edit': [], 'create': False},
    },
    'gl_account': {
        'customer': {'view': []},
        'vendor': {'view': []},
        'sales': {'view': []},
    },
    'gl_journal': {
        'customer': {'view': []},
        'vendor': {'view': []},
        'sales': {'view': []},
    },
    'contact': {
        'customer': {'view': ['id', 'email', 'name_first', 'name_last', 'phone', 'company'], 'edit': ['phone']},
        'vendor': {'view': ['id', 'email', 'name_first', 'name_last', 'phone', 'company']},
    },
}


def _build_access(model_key):
    """Default positive lists for a new model Setting (apps/core/services/access.py)."""
    from apps.core.services.access import default_access
    return default_access(model_key)

def _build_query_scope(model_key):
    if model_key in ('order', 'invoice', 'quote', 'purchase', 'workorder', 'requisition'):
        return {
            'customer': {'customer_id__in': '$user.org_ids.customer'},
            'vendor': {'vendor_id__in': '$user.org_ids.vendor'},
            'rep': {},
        }
    elif model_key in ('order_line', 'invoice_line', 'quote_line', 'purchase_line',
                        'workorder_line', 'requisition_line'):
        return {'customer': {}, 'vendor': {}}
    elif model_key in ('customer', 'vendor', 'manufacturer', 'employee', 'rep'):
        return {
            'customer': {'id__in': '$user.org_ids.customer'},
            'vendor': {'id__in': '$user.org_ids.vendor'},
        }
    elif model_key == 'cash':
        return {
            'customer': {'contact_id': '$user.contact_id'},
            'vendor': {'contact_id': '$user.contact_id'},
        }
    elif model_key in ('email', 'phone', 'address', 'domain'):
        return {
            'customer': {'contact_id': '$user.contact_id'},
            'vendor': {'contact_id': '$user.contact_id'},
        }
    elif model_key == 'ledger':
        return {
            'customer': {'org_id__in': '$user.org_ids.customer'},
            'vendor': {'org_id__in': '$user.org_ids.vendor'},
        }
    elif model_key == 'question_answer':
        return {'customer': {'parent_id__in': '$user.org_ids.customer'}}
    return {}


# ─── Behaviors and field groups now live in apps.core.services.field_behaviors


# ─── Salvage existing records ────────────────────────────────────────────

SALVAGE_PURPOSES = [
    'wc:enrichment_panels',
    'wc:db_defaults',
]


def _salvage_existing(model_key):
    """Read existing Setting records for this model and return salvaged config sections."""
    salvaged = {}
    existing = Setting.objects.filter(
        parent_model=model_key,
        purpose__in=SALVAGE_PURPOSES,
        is_active=True,
        )
    for s in existing:
        cfg = s.config or {}
        if s.purpose == 'wc:enrichment_panels':
            salvaged['enrichment'] = cfg
        elif s.purpose == 'wc:db_defaults':
            salvaged['defaults'] = cfg
    return salvaged


# ─── Build combined config ───────────────────────────────────────────────

def build_model_config(model_key):
    """Build the combined wc:model config for one model."""
    field_map = get_model_field_map(model_key)
    fields = list(field_map.keys())

    # Try salvage first, fall back to auto-generation
    salvaged = _salvage_existing(model_key)

    config = {
        'access': salvaged.get('access') or (
            _build_access(model_key) if fields else {}
        ),
        'behaviors': get_field_behaviors(model_key, field_map),
        'field_groups': get_field_groups(model_key, fields),
        'selectlists': {
            # A field with choices gets its list here, the one source the form and the door read
            # (the guessed layout types it select and carries no options; 2026-11-06).
            **{name: [{'value': c[0], 'label': str(c[1])} for c in field.choices if c[0] not in (None, '')]
               for name, field in field_map.items()
               if getattr(field, 'choices', None) and any(c[0] not in (None, '') for c in field.choices)},
            **({'purpose': SEED_PURPOSES.get(model_key) or [USER_DEFINED_PURPOSE]} if 'purpose' in field_map else {}),
            # source_name has no stored list: it is the active campaigns (select_lists.lists).
            **({'status': campaign_statuses()} if model_key == 'campaign' else {}),
            **({'status': SEED_STATUSES[model_key]} if model_key in SEED_STATUSES else {}),
        },
        'default_collapsed': salvaged.get('default_collapsed') or ['system', 'dates', 'json'],
        'enrichment': salvaged.get('enrichment', {}),
        'layout': layouts.build(model_key),
        'searches': [],
        # Each model's own defaults, with its formatting (readme 106; core/services/defaults.py).
        'defaults': shipped_defaults(model_key),
        # The order a list reads in, first guess (apps/core/services/list_order).
        'orderby': list(list_order.DEFAULT.get(model_key, [])),
    }
    return config


def rebuilt(model_key: str, stored: dict, config: dict) -> dict:
    """A stored definition with what the seed builds put in, and the company's own kept."""
    from apps.core.services import access
    out = _over(stored, config)
    out['behaviors'] = _over(stored.get('behaviors') or {}, config['behaviors'])
    # The defaults are the company's, edited through the door (terms, price level, line contacts):
    # a shipped one is added only where the company's block names none.
    held = stored.get('defaults') or {}
    out['defaults'] = {**config['defaults'], **held,
                       **{block: {**config['defaults'][block], **(held.get(block) or {})}
                          for block in ('fields', 'features') if block in config['defaults']}}
    if (stored.get('access') or {}).get('roles'):       # a stub has none, and takes the default
        out['access'] = access.grown(model_key, stored['access'])[0]
    # config.layout is the company's: only the parts it lacks are added (apps/core/layouts);
    # a superuser resets one part with POST /wcapi/setting/<id>/layout_reset/.
    out['layout'] = layouts.fill(model_key, stored.get('layout'))[0]
    # Select lists are an administrator's (purposes among them), and so is the order lists read in.
    if isinstance(stored.get('selectlists'), dict):
        out['selectlists'] = stored['selectlists']
    if isinstance(stored.get('orderby'), list):
        out['orderby'] = stored['orderby']
    return out


def _over(stored: dict, built: dict) -> dict:
    """What the seed built over what is stored; where it built nothing, the stored stays."""
    return {**built, **stored, **{k: v for k, v in built.items() if v not in ({}, [], '', None)}}


# ─── Command ─────────────────────────────────────────────────────────────

class Command(BaseCommand):
    help = 'Seed wc:model Setting records — one per model with combined definition'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help="Rebuild existing; access, layout, defaults and lists are kept (requires confirmation)")
        parser.add_argument('--dry-run', action='store_true', help='Report only')
        parser.add_argument('--model', type=str, default=None, help='Seed one model only')
        parser.add_argument('--yes', action='store_true', help='Skip confirmation prompt')

    def handle(self, *args, **options):
        from apps.core.services import access
        force = options.get('force', False)
        dry_run = options.get('dry_run', False)
        target = options.get('model')
        skip_confirm = options.get('yes', False)
        created = updated = skipped = errors = 0

        if target and target not in MODEL_REGISTRY:
            raise CommandError(f"No model is named '{target}'. Nothing was changed. The names: {', '.join(sorted(MODEL_REGISTRY))}.")
        models = {target: MODEL_REGISTRY[target]} if target else MODEL_REGISTRY

        # --force on all models is destructive — require confirmation
        if force and not target and not dry_run and not skip_confirm:
            count = len(models)
            self.stdout.write(self.style.WARNING(
                f'\n  ⚠  --force will rebuild behaviors and field_groups '
                f'on {count} model Settings.\n'
                f'  Access, layout, defaults, select lists and list order are kept.\n'
                f'  Use --model <name> to target one model, or --yes to skip this prompt.\n'
            ))
            confirm = input('  Type "yes" to proceed: ')
            if confirm.strip().lower() != 'yes':
                self.stdout.write('Aborted.')
                return

        for model_key in sorted(models.keys()):
            meta = get_model_meta(model_key)
            if not meta:
                errors += 1
                self.stderr.write(f'  {model_key}: not in registry')
                continue

            # Use meta.key for DB operations — Setting.clean() normalizes
            # parent_model to meta.key, so lookups must match.
            canonical_key = meta.key

            try:
                config = build_model_config(model_key)
            except Exception as e:
                errors += 1
                self.stderr.write(f'  {model_key}: {e}')
                continue

            if dry_run:
                section_count = sum(1 for v in config.values() if v)
                self.stdout.write(f'  {model_key}: {section_count} sections')
                created += 1
                continue

            existing = Setting.objects.filter(
                parent_model=canonical_key,
                purpose='wc:model',
            ).first()

            # A definition with no behaviors is a stub (a migration or a layout reset made it,
            # never a person): filled like a missing one. A definition with behaviors is kept
            # unless --force (fresh-install proof, 2026-11-06: specification was such a stub).
            if existing and not force and (existing.config or {}).get('behaviors'):
                skipped += 1
                continue

            expl = (
                f"Model definition for {meta.singular}. "
                f"Governs named layouts (list columns, detail fields, ui sections), "
                f"field behaviors, schema metadata, and access configuration."
            )

            if existing:
                held = (existing.config or {}).get('access') or {}
                config = rebuilt(canonical_key, existing.config or {}, config)
                existing.config = config
                existing.name = f'{meta.singular} Model Definition'
                existing.explanation = expl
                try:
                    existing.save()
                except ValidationError as e:
                    # Its kept access names what the model no longer has: prune_access_leaves mends it.
                    errors += 1
                    self.stderr.write(f'  {model_key}: not written, {e}')
                    continue
                updated += 1
                if held.get('roles'):                            # else it took the default access whole
                    for line in access.sets_left_alone(canonical_key, held, access.grown(canonical_key, held)[1]):
                        self.stdout.write(f'  {line}')
            else:
                Setting.authorized_create(
                    name=f'{meta.singular} Model Definition',
                    ida=f'wc-model-{model_key}',
                    parent_model=canonical_key,
                    purpose='wc:model',
                    scope='system',
                    config=config,
                    explanation=expl,
                )
                created += 1

            section_count = sum(1 for v in config.values() if v)
            self.stdout.write(f'  {model_key}: {section_count} sections')

        action = 'Would create' if dry_run else 'Done'
        self.stdout.write(self.style.SUCCESS(
            f'\n{action}: {created} created, {updated} updated, '
            f'{skipped} skipped, {errors} errors'
        ))
        if errors:
            raise CommandError(f'{errors} model definition(s) were not seeded; each is named above.')
