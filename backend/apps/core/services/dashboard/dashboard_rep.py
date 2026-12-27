"""Rep card: how many reps its viewer sees, and how many are active.

It said YTD Sales and YTD Orders too, read from financial keys no rep record has, so both were
always zero (2026-12-26). What a rep sold is in the commission report.
"""
from apps.core.services.dashboard.dd_card_metrics import card_metrics


def get_rep_summary(actor) -> dict:
    return card_metrics({'model': 'rep', 'metrics': [
        {'agg': 'count', 'label': 'Count'},
        {'agg': 'count', 'label': 'Active', 'filters': {'status': 'active'}},
    ]}, actor)
