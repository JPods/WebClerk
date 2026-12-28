"""Dashboard card figures, computed by the server over every row the asker may see.

A dd_card (the wc:dd_card Setting, shipped in the bundles) names a model, filters, metrics and an optional
distribution. The browser used to fetch 500 rows and add them up itself, reading r['total'] on a
record that carries totals.total, so every card said $0.00 (FAULT 20261103T221823). The server is
the source of truth (Bill, 2026-11-04); the browser only formats what comes back.

A metric field is a concrete field ('amount') or a path into a JSON field ('totals.total').
A name the model lacks is refused with the path it probably meant. The rows are the ones the
list would show this person (record_serialize.visible_queryset): a card never totals what its
viewer cannot open. Nor does it show, or choose its rows by, a field the viewer's role does not
view (Q572): the check is the list's own (_may_choose_by), and it is refused by name. offered()
takes the same cards out of the Setting before it is served, so a dashboard draws only what this
login can fill.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import Avg, Count, F, FloatField, JSONField, Q, Sum
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast

from apps.core.constants.filter_operators import ALLOWED_LOOKUPS
from apps.core.constants.model_registry import get_model_meta
from apps.core.services import access
from apps.core.services.door import Refused, as_actor
from apps.core.services.field_projection import criteria_paths
from apps.core.services.record_serialize import visible_queryset


def _number(value) -> float | int:
    if value is None:
        return 0
    if isinstance(value, Decimal):
        return float(value)
    return value


def _expression(model, model_key: str, path: str):
    """The ORM expression for a metric field: the column, or the JSON key cast to a number."""
    root, _, rest = path.partition('.')
    try:
        field = model._meta.get_field(root)
    except Exception:
        field = None
    if field is None or not getattr(field, 'concrete', False):
        hint = ''
        if 'totals' in {f.name for f in model._meta.concrete_fields} and '.' not in path:
            hint = f" A transaction's figures are in totals: 'totals.{path}'."
        raise Refused(400, 'unknown_field', f"{model_key} has no field '{path}'.{hint}",
                      {'model_name': model_key, 'field': path})
    if not rest:
        return F(root)
    if not isinstance(field, JSONField):
        raise Refused(400, 'unknown_field', f"{model_key}.{root} is not JSON; '{path}' has no keys.",
                      {'model_name': model_key, 'field': path})
    expr = root
    for key in rest.split('.'):
        expr = KeyTextTransform(key, expr)
    return Cast(expr, FloatField())


def _sum(qs, expr) -> float:
    return _number(qs.annotate(_v=expr).aggregate(s=Sum('_v'))['s'])


def _metric(qs, model, model_key, m: dict) -> dict:
    agg = m.get('agg')
    if m.get('filters'):
        qs = qs.filter(**m['filters'])
    if m.get('exclude'):            # rows a metric leaves out (a cash card's adjustments, plan 102)
        qs = qs.exclude(**m['exclude'])
    if agg == 'count':
        value: float | int = qs.count()
    elif agg == 'sum':
        value = _sum(qs, _expression(model, model_key, m['field']))
    elif agg == 'avg':
        value = _number(qs.annotate(_v=_expression(model, model_key, m['field'])).aggregate(a=Avg('_v'))['a'])
    elif agg in ('margin_pct', 'pct'):
        first, second = (m.get('fields') or [None, None])[:2]
        a = _sum(qs, _expression(model, model_key, first))
        b = _sum(qs, _expression(model, model_key, second))
        if agg == 'margin_pct':
            value = (a - b) / a * 100 if a > 0 else 0
        else:
            value = a / b * 100 if b > 0 else 0
            if m.get('invert'):
                value = 100 - value
    else:
        raise Refused(400, 'unknown_agg', f"A card metric is count, sum, avg, margin_pct or pct, not '{agg}'.",
                      {'model_name': model_key, 'agg': agg})
    out = {'label': m.get('label', ''), 'value': value}
    if m.get('format'):
        out['format'] = m['format']
    return out


def _distribution(qs, model, model_key, dist: dict) -> list[dict]:
    field = dist.get('field') or ''
    labels = list(dist.get('labels') or [])
    if dist.get('type') == 'category':
        _expression(model, model_key, field)
        return [{'label': label, 'count': qs.filter(**{field.replace('.', '__'): label}).count()} for label in labels]
    buckets = list(dist.get('buckets') or [])
    qs = qs.annotate(_v=_expression(model, model_key, field))
    edges = [None] + buckets + [None]
    out = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        q = Q()
        if lo is not None:
            q &= Q(_v__gte=lo)
        if hi is not None:
            q &= Q(_v__lt=hi)
        out.append({'label': labels[i] if i < len(labels) else f'{lo}-{hi}',
                    'count': qs.filter(q).count()})
    return out


def _chosen_by(filters: dict) -> list[str]:
    """The dotted paths a filter dict chooses rows by: 'totals__cost__gte' is totals.cost."""
    paths = []
    for key in filters or {}:
        parts = str(key).split('__')
        if len(parts) > 1 and parts[-1] in ALLOWED_LOOKUPS:
            parts = parts[:-1]
        paths.append('.'.join(parts))
    return paths


def _metric_paths(m: dict) -> list[str]:
    figures = (m.get('fields') or [])[:2] if m.get('agg') in ('margin_pct', 'pct') else [m.get('field')]
    if m.get('agg') == 'count':          # a count reads no field: it says how many rows there are
        figures = []
    return [p for p in figures if p] + _chosen_by(m.get('filters')) + _chosen_by(m.get('exclude'))


def _judge(actor, model_key: str):
    """``hidden(paths)``: those of ``paths`` this actor's role may not view on the model; None when
    the role views nothing of it."""
    from apps.core.utils import registry
    from apps.core.views.wcapi import WCAPIGetView
    criteria = criteria_paths(actor, model_key)
    if criteria is not None and not criteria:
        return None
    model = registry.resolve(model_key)
    json_columns = {f.name for f in model._meta.concrete_fields if isinstance(f, JSONField)}

    fields = {f.name for f in model._meta.get_fields()} | {f.attname for f in model._meta.concrete_fields}

    def may(path: str) -> bool:
        if path.partition('.')[0] not in fields:
            return True                  # no field at all: _expression, or the filter itself, says so
        # A path has keys only inside a JSON column: through a link it is another record's field,
        # which this model's list says nothing about.
        if criteria is not None and '.' in path and path.partition('.')[0] not in json_columns:
            return False
        return WCAPIGetView._may_choose_by(model_key, model, path, criteria)
    return lambda paths: [p for p in dict.fromkeys(paths) if not may(p)]


def _held_to_the_role(actor, model_key: str, params: dict) -> None:
    hidden = _judge(actor, model_key)
    if hidden is None:
        raise Refused(403, 'model_not_viewable', f'Your role does not view {model_key} records, so it has no '
                      f'{model_key} card. An admin sets which records a role views.', {'model_name': model_key})
    paths = _chosen_by(params.get('filters')) + _chosen_by(params.get('exclude'))
    paths += [p for m in params.get('metrics') or [] for p in _metric_paths(m)]
    if params.get('distribution'):
        paths.append(params['distribution'].get('field') or '')
    names = hidden(paths)
    if names:
        raise Refused(403, 'field_not_viewable', f"{model_key}: this card is made from {', '.join(map(repr, names))}, "
                      f'which your role may not view. An admin sets which fields a role views.',
                      {'model_name': model_key, 'fields': names})


def offered(actor, config: dict) -> dict:
    """The dd_card config with only what this actor can fill: a card on a model their role does not
    view, or whose action their role may not run, is left out, and so are a card's figures and
    buckets on fields the role does not view."""
    from apps.core.views.manage_view import _role_refusal
    actor = as_actor(actor)
    if not actor.is_guarded or not isinstance(config.get('cards'), dict):
        return config
    cards = {}
    for name, card in config['cards'].items():
        if card.get('server_action') and _role_refusal(card['server_action'], access.own_role(actor.user)):
            continue
        if get_model_meta(access.model_key(name) or '') is None:      # a card on no model (dbsr_health)
            if card.get('server_action'):
                cards[name] = card
            continue
        hidden = _judge(actor, access.model_key(name))
        if hidden is None or hidden(_chosen_by(card.get('filters')) + _chosen_by(card.get('exclude'))):
            continue
        kept = {**card, 'metrics': [m for m in card.get('metrics') or [] if not hidden(_metric_paths(m))]}
        if card.get('distribution') and hidden([card['distribution'].get('field') or '']):
            del kept['distribution']
        if kept['metrics'] or kept.get('distribution') or card.get('server_action'):
            cards[name] = kept
    return {**config, 'cards': cards}


def card_metrics(params: dict, actor) -> dict[str, Any]:
    """{'metrics': [{label, value, format?}], 'distribution': [{label, count}], 'held_counts': [...]} for one
    card; held_counts are the planned and no-journal documents of a card on documents (held_counts.py)."""
    from apps.core.services.dashboard.held_counts import held_counts
    actor = as_actor(actor)
    model_key = access.model_key(params.get('model') or '')
    meta = get_model_meta(model_key) if model_key else None
    if meta is None:
        raise Refused(404, 'unknown_model', f"No model '{params.get('model')}' for a card.",
                      {'model_name': params.get('model')})
    _held_to_the_role(actor, model_key, params)
    # The rows the list shows this person (one read gate: level, role block, id scope).
    model, qs = visible_queryset(model_key, actor=actor)
    qs = qs.filter(**(params.get('filters') or {})).exclude(**(params.get('exclude') or {}))
    metrics = [_metric(qs, model, model_key, m) for m in (params.get('metrics') or [])]
    distribution = _distribution(qs, model, model_key, params['distribution']) if params.get('distribution') else []
    return {'metrics': metrics, 'distribution': distribution,
            'held_counts': held_counts(actor, [model_key], params.get('filters'))}
