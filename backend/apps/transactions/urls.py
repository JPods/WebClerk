from django.urls import path

from apps.transactions.views.cash_views import (
    cash_status,
    gateway_config,
)

app_name = 'transactions'

urlpatterns = [
    # A document from a document is a command: POST /wcapi/<source>/<id>/to_<target>/ (services/convert).

    # Cash operations
    path('cash/<int:cash_id>/status/', cash_status, name='cash_status'),
    path('cash/gateway-config/', gateway_config, name='gateway_config'),
]
