"""Customer card: how many of the customers its viewer sees are active, prospects or neither."""
from apps.core.services.dashboard.dd_card_metrics import card_metrics


def get_customer_summary(actor) -> dict:
    return card_metrics({'model': 'customer', 'metrics': [
        {'agg': 'count', 'label': 'Count'},
        {'agg': 'count', 'label': 'Active', 'filters': {'status': 'active'}},
        {'agg': 'count', 'label': 'Prospect', 'filters': {'status': 'prospect'}},
        {'agg': 'count', 'label': 'Inactive', 'exclude': {'status__in': ['active', 'prospect']}},
    ]}, actor)
