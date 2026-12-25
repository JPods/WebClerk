"""Template field discovery — the fields a {{model.field}} placeholder may name.

One function:
  get_template_fields(model_name) → available fields + related models
"""
from typing import Any, Dict, List

from django.db import models as dj_models


def _get_model_class(model_name: str):
    """Resolve model class from slug via model registry."""
    from apps.core.constants.model_registry import get_model
    return get_model(model_name)


def get_template_fields(model_name: str) -> Dict[str, Any]:
    """Return available fields for a model, including JSON subfields and related models.

    Args:
        model_name: e.g. "order", "invoice", "contact"

    Returns:
        {
            "model": "order",
            "fields": ["ida", "status", "dt", "due_date", ...],
            "json_fields": {
                "totals": ["total", "amount", "tax", "shipping", "received", "balance"],
                "price": ["unit", "discount_percent", "discount_amount"],
                "totals": ["amount", "discount", "tax", "shipping", "other", "total", "cost", "margin"],
                ...
            },
            "related": {
                "customer": ["ida", "display_name", "company", "email", "phone", "credit_limit"],
                "contact": ["name_first", "name_last", "email", "phone"],
                "lines": ["item.ida", "item.description", "quantity.staged", "price.unit", "totals.amount"]
            },
            "examples": [
                "{{order.ida}}", "{{order.totals.total}}", "{{customer.company}}", "{{contact.name_first}}"
            ]
        }
    """
    model_cls = _get_model_class(model_name)
    if not model_cls:
        return {'error': f'Model {model_name} not found'}

    # Get direct fields
    fields = []
    json_fields = {}
    fk_models = {}

    for field in model_cls._meta.get_fields():
        name = field.name
        if name.startswith('_') or name in ('id', 'password'):
            continue

        if isinstance(field, dj_models.JSONField):
            fields.append(name)
            # Document known JSON subfields
            json_fields[name] = _get_json_subfields(model_name, name)
        elif isinstance(field, (dj_models.ForeignKey, dj_models.OneToOneField)):
            related_model = field.related_model
            fk_name = name.replace('_fk', '').replace('_id', '')
            fk_models[fk_name] = _get_model_fields_simple(related_model)
            fields.append(f'{name}_id')
        elif isinstance(field, (dj_models.ManyToOneRel, dj_models.ManyToManyRel)):
            continue  # Skip reverse relations
        else:
            fields.append(name)

    # Build examples
    examples = [f'{{{{{model_name}.{f}}}}}' for f in fields[:5]]
    for jf, subfields in json_fields.items():
        if subfields:
            examples.append(f'{{{{{model_name}.{jf}.{subfields[0]}}}}}')
    for rel_name, rel_fields in fk_models.items():
        if rel_fields:
            examples.append(f'{{{{{rel_name}.{rel_fields[0]}}}}}')

    return {
        'model': model_name,
        'fields': sorted(fields),
        'json_fields': json_fields,
        'related': fk_models,
        'examples': examples,
    }


def _get_json_subfields(model_name: str, field_name: str) -> List[str]:
    """Return known subfield keys for common JSON fields."""
    KNOWN_JSON = {
        'totals': ['total', 'amount', 'tax', 'shipping', 'other', 'received', 'balance',
                    'sell_total', 'cost_total', 'margin', 'margin_pct'],
        'price': ['unit', 'discount_percent', 'discount_amount', 'base', 'retail',
                  'wholesale', 'distributor', 'sample', 'currency'],
        'cost': ['unit', 'standard', 'avg', 'last'],
        'quantity': ['staged', 'active', 'remaining', 'received', 'shipped',
                     'on_hand', 'on_so', 'on_po', 'on_qt', 'available'],
        'item': ['item_id', 'ida_item', 'description', 'unit_measure'],
        'tax': ['rate', 'amount', 'jurisdiction', 'taxable_amount'],
        'physical': ['weight', 'dimensions', 'packages'],
        'finance': ['terms', 'credit_limit', 'balance'],
        'metadata': ['source', 'project_name'],
        'refs': ['links', 'source'],
        'comments': ['notes', 'public', 'internal'],
        'action': ['en'],
        'description': ['en'],
    }
    return KNOWN_JSON.get(field_name, [])


def _get_model_fields_simple(model_cls) -> List[str]:
    """Get simple field names from a model (no reverse relations)."""
    fields = []
    for field in model_cls._meta.get_fields():
        name = field.name
        if name.startswith('_') or name in ('id', 'password'):
            continue
        if isinstance(field, (dj_models.ManyToOneRel, dj_models.ManyToManyRel)):
            continue
        if isinstance(field, (dj_models.ForeignKey, dj_models.OneToOneField)):
            fields.append(f'{name}_id')
        else:
            fields.append(name)
    return sorted(fields[:20])  # Cap at 20 for readability
