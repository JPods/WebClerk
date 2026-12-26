from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.models.report import Report
from apps.core.services.report_registry import REPORT_PURPOSE_SEARCH


# Saved searches live as Report records with purpose 'search-stored' — that
# is what marks a report as a search rather than a form or a print template.
# Date-range presets are handled by the built-in date_between function.

SEARCH_PRESETS = [
    {
        'ida': 'search-assigned-period',
        'name': 'Actions: Assigned To in Period',
        'description': 'Filter actions by assignee within a date range.',
        'target_model': 'action',
        'config': {
            'request_keyword': 'assigned_to',
            'request_filters': {
                'begin': {'field': 'dt_created', 'lookup': 'gte'},
                'end': {'field': 'dt_created', 'lookup': 'lte'},
            },
            'ordering': '-dt_created',
            'pagination': {'limit': 50, 'offset': 0},
        },
    },
    {
        'ida': 'search-assigned-active',
        'name': 'Actions: Assigned Active',
        'description': 'Filter active actions by assignee.',
        'target_model': 'action',
        'config': {
            'request_keyword': 'assigned_to',
            'request_filters': {
                'is_active': {'field': 'is_active', 'lookup': 'exact'},
            },
            'ordering': '-dt_created',
            'pagination': {'limit': 50, 'offset': 0},
        },
    },
    {
        'ida': 'search-assigned-priority',
        'name': 'Actions: Active by Priority',
        'description': 'Filter active actions by assignee and priority.',
        'target_model': 'action',
        'config': {
            'request_keyword': 'assigned_to',
            'request_filters': {
                'is_active': {'field': 'is_active', 'lookup': 'exact'},
                'priority': {'field': 'priority', 'lookup': 'exact'},
            },
            'ordering': '-dt_created',
            'pagination': {'limit': 50, 'offset': 0},
        },
    },
    {
        'ida': 'search-questions-bill',
        'name': 'Questions for the owner',
        'description': 'Questions that neither Alice nor Claude can answer.',
        'target_model': 'action',
        'config': {
            'ordering': '-dt_created',
            'pagination': {'limit': 50, 'offset': 0},
            'request_filters': {
                'status': {'field': 'status', 'value': 'pending', 'lookup': 'exact'},
                'metadata__source': {'field': 'metadata__source', 'value': 'question-for-bill', 'lookup': 'exact'},
            },
        },
    },
    {
        'ida': 'search-support-qa',
        'name': 'Support Q&A',
        'description': 'Search answered support questions. Highest-scored answers first.',
        'target_model': 'document',
        'config': {
            'ordering': '-config__score_avg',
            'pagination': {'limit': 50, 'offset': 0},
            'search_fields': ['name', 'body', 'description'],
            'request_filters': {
                'status': {'field': 'status', 'value': 'published', 'lookup': 'exact'},
                'config__purpose': {'field': 'config__purpose', 'value': 'support-qa', 'lookup': 'exact'},
            },
        },
    },
    {
        'ida': 'search-low-scored',
        'name': 'Low-Scored Answers',
        'description': 'Answered questions with low user scores. Need better answers or rephrasing.',
        'target_model': 'document',
        'config': {
            'ordering': 'config__score_avg',
            'pagination': {'limit': 50, 'offset': 0},
            'request_filters': {
                'status': {'field': 'status', 'value': 'needs-review', 'lookup': 'exact'},
                'config__purpose': {'field': 'config__purpose', 'value': 'support-qa', 'lookup': 'exact'},
            },
        },
    },
    {
        'ida': 'search-unanswered',
        'name': 'Unanswered Questions',
        'description': 'Questions waiting for answers. Oldest first.',
        'target_model': 'document',
        'config': {
            'ordering': 'dt_created',
            'pagination': {'limit': 50, 'offset': 0},
            'request_filters': {
                'status': {'field': 'status', 'value': 'draft', 'lookup': 'exact'},
                'config__purpose': {'field': 'config__purpose', 'value': 'support-qa', 'lookup': 'exact'},
            },
        },
    },
    {
        # Alice's log (migration 0099): every anomaly but select-list values, which are settings.
        'ida': 'search-unusual-transactions',
        'name': 'Unusual transactions',
        'description': "Alice's log of unusual transactions: every anomaly she found, newest first.",
        'target_model': 'alice_observation',
        'config': {
            'filters': {'category': 'anomaly', 'exclude__dedup_key__icontains': 'select_unlisted'},
            'ordering': '-dt_created',
            'rules': [
                {'field': 'category', 'lookup': 'exact', 'operatorKey': 'eq', 'value': 'anomaly',
                 'combine': '', 'valueType': 'text'},
                {'field': 'dedup_key', 'lookup': 'icontains', 'operatorKey': 'not_contains',
                 'value': 'select_unlisted', 'combine': 'AND', 'valueType': 'text'},
            ],
        },
    },
    {
        # The cleanup console (migration 0103): the corrections Alice proposed that nobody has decided.
        'ida': 'search-proposed-corrections',
        'name': 'Proposed corrections',
        'description': 'The data cleanup: each change Alice proposes and nobody has confirmed or refused yet.',
        'target_model': 'alice_observation',
        'config': {
            'filters': {'category': 'correction', 'status': 'proposed'},
            'ordering': '-dt_created',
            'rules': [
                {'field': 'category', 'lookup': 'exact', 'operatorKey': 'eq', 'value': 'correction',
                 'combine': '', 'valueType': 'text'},
                {'field': 'status', 'lookup': 'exact', 'operatorKey': 'eq', 'value': 'proposed',
                 'combine': 'AND', 'valueType': 'text'},
            ],
        },
    },
]


class Command(BaseCommand):
    help = "Seed saved search presets as Report records"

    def handle(self, *args, **options):
        created = 0
        updated = 0

        for preset in SEARCH_PRESETS:
            _, was_created = Report.objects.update_or_create(
                ida=preset['ida'],
                defaults={
                    'name': preset['name'],
                    'description': preset['description'],
                    'category': 'search',
                    'purpose': REPORT_PURPOSE_SEARCH,
                    'output_type': 'search',
                    'target_model': preset['target_model'],
                    'config': preset['config'],
                    'is_active': True,
                },
            )
            if was_created:
                created += 1
            else:
                updated += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded search presets: created={created}, updated={updated}, total={len(SEARCH_PRESETS)}"
            )
        )