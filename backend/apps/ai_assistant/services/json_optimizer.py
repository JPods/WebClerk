"""
5B. JSON Envelope Analysis — what .refs, .prefs and .metadata carry. It writes no record.

Scans denormalized JSON fields for bloat: orphaned links, duplicate keywords,
stale flags, and unused prefs keys, and reports them. Keywords are rebuilt by
common.tasks.refresh_keywords_task and missing keys by ensure_model_defaults.

Usage:
    from apps.ai_assistant.services.json_optimizer import JSONOptimizer

    optimizer = JSONOptimizer()
    report = optimizer.analyze_all(limit=500)
    print(optimizer.format_report(report))
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from django.apps import apps
from django.utils import timezone

logger = logging.getLogger(__name__)


# ── Keys known to be actively used by r25 frontend ─────────────────────
ACTIVE_PREFS_KEYS = {
    "display", "notifications", "defaults", "view_mode",
    "list_columns", "sort_order", "filters",
}

ACTIVE_METADATA_FLAGS = {
    "schema_rev", "keywords_pending", "verified",
}

# Maximum age (in days) for metadata.history entries before they're stale
HISTORY_RETENTION_DAYS = 365 * 2  # 2 years


class JSONOptimizer:
    """Analyze denormalized JSON fields."""

    def __init__(self, use_llm: bool = False):
        self.use_llm = use_llm
        self._client = None

    def _get_client(self):
        if self._client is None and self.use_llm:
            from apps.ai_assistant.services.ollama_client import OllamaClient
            self._client = OllamaClient()
        return self._client

    # ── Refs analysis ──────────────────────────────────────────────────

    def analyze_refs(self, obj) -> dict[str, Any]:
        """Analyze a single record's refs JSON for optimization opportunities."""
        issues = []
        refs = getattr(obj, "refs", None)
        if not isinstance(refs, dict):
            return {"issues": [], "bytes": 0}

        import json
        byte_size = len(json.dumps(refs))

        # 1. Duplicate keywords
        keywords = refs.get("keywords", [])
        if isinstance(keywords, list) and len(keywords) != len(set(k.lower() if isinstance(k, str) else k for k in keywords)):
            dupes = [k for k, cnt in Counter(
                k.lower() if isinstance(k, str) else k for k in keywords
            ).items() if cnt > 1]
            issues.append({
                "type": "duplicate_keywords",
                "detail": f"{len(dupes)} duplicate keywords: {dupes[:5]}",
                "severity": "low",
            })

        # 2. Empty keywords
        empty_kw = [k for k in keywords if isinstance(k, str) and not k.strip()]
        if empty_kw:
            issues.append({
                "type": "empty_keywords",
                "detail": f"{len(empty_kw)} empty/whitespace-only keywords",
                "severity": "low",
            })

        # 3. Orphaned links (reference IDs to deleted records)
        links = refs.get("links", {})
        if isinstance(links, dict):
            for model_key, ids_or_dicts in links.items():
                if isinstance(ids_or_dicts, list):
                    # Check for empty lists
                    if not ids_or_dicts:
                        issues.append({
                            "type": "empty_link_list",
                            "detail": f"refs.links.{model_key} is empty list",
                            "severity": "low",
                        })
                    # Check for None/null entries
                    nulls = [i for i, v in enumerate(ids_or_dicts) if v is None]
                    if nulls:
                        issues.append({
                            "type": "null_link_entries",
                            "detail": f"refs.links.{model_key} has {len(nulls)} null entries",
                            "severity": "medium",
                        })

        # 4. Oversized refs (> 32KB)
        if byte_size > 32768:
            issues.append({
                "type": "oversized_refs",
                "detail": f"refs is {byte_size:,} bytes (> 32KB threshold)",
                "severity": "high",
            })

        return {"issues": issues, "bytes": byte_size}

    # ── Prefs analysis ─────────────────────────────────────────────────

    def analyze_prefs(self, obj) -> dict[str, Any]:
        """Analyze prefs JSON for unused or stale keys."""
        issues = []
        prefs = getattr(obj, "prefs", None)
        if not isinstance(prefs, dict):
            return {"issues": [], "bytes": 0}

        import json
        byte_size = len(json.dumps(prefs))

        # Find keys not in the active set
        unknown_keys = set(prefs.keys()) - ACTIVE_PREFS_KEYS
        if unknown_keys:
            issues.append({
                "type": "unknown_prefs_keys",
                "detail": f"Prefs keys not recognized by r25: {sorted(unknown_keys)}",
                "severity": "low",
            })

        # Empty prefs values
        empty_vals = [k for k, v in prefs.items() if v is None or v == {} or v == [] or v == ""]
        if empty_vals:
            issues.append({
                "type": "empty_prefs_values",
                "detail": f"Empty prefs values: {empty_vals}",
                "severity": "low",
            })

        return {"issues": issues, "bytes": byte_size}

    # ── Metadata analysis ──────────────────────────────────────────────

    def analyze_metadata(self, obj) -> dict[str, Any]:
        """Analyze metadata JSON for stale flags, oversized history, etc."""
        issues = []
        metadata = getattr(obj, "metadata", None)
        if not isinstance(metadata, dict):
            return {"issues": [], "bytes": 0}

        import json
        byte_size = len(json.dumps(metadata))

        # 1. Stale flags
        flags = metadata.get("flags", {})
        if isinstance(flags, dict):
            unknown_flags = set(flags.keys()) - ACTIVE_METADATA_FLAGS
            if unknown_flags:
                issues.append({
                    "type": "stale_flags",
                    "detail": f"Metadata flags not in active set: {sorted(unknown_flags)}",
                    "severity": "low",
                })

        # 2. Missing required structure
        for required in ("history", "flags", "versioning"):
            if required not in metadata:
                issues.append({
                    "type": "missing_metadata_key",
                    "detail": f"metadata.{required} is missing",
                    "severity": "medium",
                })

        # 3. Oversized metadata
        if byte_size > 65536:
            issues.append({
                "type": "oversized_metadata",
                "detail": f"metadata is {byte_size:,} bytes (> 64KB threshold)",
                "severity": "high",
            })

        return {"issues": issues, "bytes": byte_size}

    # ── Bulk operations ────────────────────────────────────────────────

    def analyze_model(self, model_name: str, limit: int = 500) -> dict[str, Any]:
        """Analyze all records of a model for JSON optimization opportunities."""
        from common.models import BaseModel

        model_cls = None
        for m in apps.get_models():
            if m.__name__.lower() == model_name.lower() and issubclass(m, BaseModel):
                model_cls = m
                break

        if model_cls is None:
            return {"model": model_name, "error": f"Model '{model_name}' not found"}

        total_issues = Counter()
        total_bytes = {"refs": 0, "prefs": 0, "metadata": 0}
        records_with_issues = 0
        processed = 0

        qs = model_cls.objects.filter(is_active=True).order_by("pk")[:limit]
        for obj in qs.iterator(chunk_size=200):
            processed += 1
            has_issue = False

            if hasattr(obj, "refs"):
                r = self.analyze_refs(obj)
                total_bytes["refs"] += r["bytes"]
                for issue in r["issues"]:
                    total_issues[issue["type"]] += 1
                    has_issue = True

            if hasattr(obj, "prefs"):
                p = self.analyze_prefs(obj)
                total_bytes["prefs"] += p["bytes"]
                for issue in p["issues"]:
                    total_issues[issue["type"]] += 1
                    has_issue = True

            if hasattr(obj, "metadata"):
                m = self.analyze_metadata(obj)
                total_bytes["metadata"] += m["bytes"]
                for issue in m["issues"]:
                    total_issues[issue["type"]] += 1
                    has_issue = True

            if has_issue:
                records_with_issues += 1

        return {
            "model": model_name,
            "processed": processed,
            "records_with_issues": records_with_issues,
            "issue_counts": dict(total_issues),
            "total_bytes": total_bytes,
            "avg_bytes": {
                k: round(v / processed) if processed else 0
                for k, v in total_bytes.items()
            },
        }

    def analyze_all(self, limit: int = 500) -> dict[str, Any]:
        """Analyze all BaseModel subclasses for JSON optimization."""
        from common.models import BaseModel

        results = {}
        for model_cls in apps.get_models():
            if not issubclass(model_cls, BaseModel) or model_cls is BaseModel:
                continue
            name = model_cls.__name__.lower()
            results[name] = self.analyze_model(name, limit=limit)

        total_issues = sum(
            r.get("records_with_issues", 0) for r in results.values()
        )
        return {
            "models_analyzed": len(results),
            "total_records_with_issues": total_issues,
            "per_model": results,
        }

    # ── Report ─────────────────────────────────────────────────────────

    def format_report(self, report: dict[str, Any]) -> str:
        """Format analysis report as markdown."""
        lines = [
            "# JSON Envelope Optimization Report",
            f"Generated: {timezone.now():%Y-%m-%d %H:%M}",
            "",
            f"**Models analyzed:** {report.get('models_analyzed', 0)}",
            f"**Records with issues:** {report.get('total_records_with_issues', 0)}",
            "",
        ]

        for model_name, data in report.get("per_model", {}).items():
            if "error" in data:
                lines.append(f"## {model_name.title()}\n⚠️ {data['error']}\n")
                continue

            issues = data.get("issue_counts", {})
            if not issues:
                continue

            avg = data.get("avg_bytes", {})
            lines.extend([
                f"## {model_name.title()}",
                f"- Processed: {data.get('processed', 0)}",
                f"- Records with issues: {data.get('records_with_issues', 0)}",
                f"- Avg bytes: refs={avg.get('refs', 0)}, prefs={avg.get('prefs', 0)}, metadata={avg.get('metadata', 0)}",
                f"- Issues:",
            ])
            for issue_type, count in sorted(issues.items()):
                lines.append(f"  - {issue_type}: {count}")
            lines.append("")

        return "\n".join(lines)
