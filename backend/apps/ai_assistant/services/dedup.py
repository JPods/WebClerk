"""
Duplicate detection — an Alice skill. It finds and counts; it changes nothing.

A person merges what it finds, in the duplicates panel (core/services/record_dedup.py): a merge moves
what named the record that goes, and deletes it through the delete door.

Usage:
    from apps.ai_assistant.services.dedup import DedupService

    groups = DedupService().scan_model('orgbase', limit=500)
"""
from __future__ import annotations

import logging
from typing import Optional

from django.apps import apps

logger = logging.getLogger(__name__)

# Matching strategies per model — (field_group_name, field_list, threshold_description)
MATCH_STRATEGIES: dict[str, list[tuple[str, list[str], str]]] = {
    'orgbase': [
        ('name_zip', ['display_name__8', 'address__zip__5'], 'First 8 chars of name + first 5 chars of zip'),
        ('email', ['email__exact'], 'Exact email match'),
        ('phone', ['phone__digits_last_7'], 'Last 7 digits of phone'),
    ],
    'contact': [
        ('name_email', ['name__lower', 'email__exact'], 'Same name (case-insensitive) + same email'),
        ('email', ['email__exact'], 'Exact email match'),
        ('phone', ['phone__digits_last_7'], 'Last 7 digits of phone'),
    ],
    'item': [
        ('sku', ['sku__exact'], 'Exact SKU match'),
        ('name_vendor', ['name__lower', 'vendor_id__exact'], 'Same name + same vendor'),
        ('upc', ['upc__exact'], 'Exact UPC match'),
    ],
}


def _normalize_for_match(value: str, rule: str) -> str:
    """Apply a matching rule to normalize a value for comparison."""
    if not value:
        return ''
    if rule.endswith('__lower'):
        return value.strip().lower()
    if '__' in rule:
        parts = rule.split('__')
        if len(parts) >= 2:
            if parts[-1].isdigit():
                # Prefix match: field__8 means first 8 chars
                n = int(parts[-1])
                return value.strip().lower()[:n]
            if parts[-1] == 'exact':
                return value.strip().lower()
            if parts[-1] == 'digits_last_7':
                digits = ''.join(c for c in value if c.isdigit())
                return digits[-7:] if len(digits) >= 7 else digits
    return value.strip().lower()


def _extract_field_value(obj, field_spec: str) -> str:
    """Extract a field value from an object, supporting dotted paths into JSON fields."""
    # field_spec format: "field__rule" or "field__subfield__rule"
    parts = field_spec.split('__')
    field_name = parts[0]

    val = getattr(obj, field_name, None)
    if val is None:
        return ''

    # Walk into JSON/dict fields
    if isinstance(val, dict) and len(parts) >= 3:
        # e.g., address__zip__5 → obj.address['zip'], then first 5 chars
        subfield = parts[1]
        val = val.get(subfield, '')

    if not isinstance(val, str):
        val = str(val) if val else ''

    return val


class DedupService:
    """Alice's duplicate detection."""

    def scan_model(
        self,
        model_name: str,
        limit: int = 500,
        strategy_name: Optional[str] = None,
    ) -> list[dict]:
        """Scan a model for duplicate candidates.

        Returns a list of duplicate groups:
        [
            {
                'strategy': 'name_zip',
                'match_key': 'acme wi_531',
                'retained_id': 123,       # highest health_rating
                'duplicate_ids': [456, 789],
                'record_count': 3,
                'confidence': 'high',
            },
            ...
        ]
        """
        strategies = MATCH_STRATEGIES.get(model_name.lower(), [])
        if not strategies:
            logger.warning('No match strategies defined for model: %s', model_name)
            return []

        if strategy_name:
            strategies = [s for s in strategies if s[0] == strategy_name]

        # Resolve model
        model_map = {
            'orgbase': ('orgs', 'OrgBase'),
            'contact': ('core', 'Contact'),
            'item': ('products', 'Item'),
        }
        app_model = model_map.get(model_name.lower())
        if not app_model:
            logger.warning('Unknown model for dedup: %s', model_name)
            return []

        Model = apps.get_model(*app_model)
        qs = Model.objects.filter(is_active=True).order_by('pk')[:limit]
        records = list(qs)

        all_groups = []
        seen_ids = set()

        for strat_name, field_specs, description in strategies:
            # Build match keys
            buckets: dict[str, list] = {}
            for obj in records:
                if obj.pk in seen_ids:
                    continue
                key_parts = []
                skip = False
                for spec in field_specs:
                    raw_val = _extract_field_value(obj, spec)
                    normalized = _normalize_for_match(raw_val, spec)
                    if not normalized:
                        skip = True
                        break
                    key_parts.append(normalized)
                if skip:
                    continue
                match_key = '|'.join(key_parts)
                buckets.setdefault(match_key, []).append(obj)

            # Groups with 2+ records are duplicates
            for match_key, group in buckets.items():
                if len(group) < 2:
                    continue

                # Retained = highest health_rating, then lowest pk (oldest)
                group.sort(key=lambda o: (-getattr(o, 'health_rating', 0), o.pk))
                retained = group[0]
                duplicates = group[1:]

                # Mark these IDs as seen so other strategies don't re-match
                for obj in group:
                    seen_ids.add(obj.pk)

                should_escalate = (
                    len(duplicates) > 5
                    or any(
                        getattr(d, 'health_rating', 0) > getattr(retained, 'health_rating', 0)
                        for d in duplicates
                    )
                )

                all_groups.append({
                    'strategy': strat_name,
                    'strategy_description': description,
                    'model': model_name,
                    'match_key': match_key,
                    'retained_id': retained.pk,
                    'retained_name': getattr(retained, 'display_name', '') or getattr(retained, 'name', ''),
                    'duplicate_ids': [d.pk for d in duplicates],
                    'record_count': len(group),
                    'confidence': 'high' if strat_name in ('email', 'sku', 'upc') else 'medium',
                    'escalate': should_escalate,
                })

        logger.info(
            'Dedup scan: model=%s records=%d groups=%d',
            model_name, len(records), len(all_groups),
        )
        return all_groups

    def scan_all(self, limit_per_model: int = 500) -> dict:
        """Scan all configured models for duplicates. Nightly task entry point."""
        results = {}
        for model_name in MATCH_STRATEGIES:
            groups = self.scan_model(model_name, limit=limit_per_model)
            results[model_name] = {
                'groups_found': len(groups),
                'total_duplicates': sum(len(g['duplicate_ids']) for g in groups),
                'escalations': sum(1 for g in groups if g.get('escalate')),
            }
        return results
