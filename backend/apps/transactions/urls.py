from django.urls import path

from apps.transactions.views.cash_views import (
    gateway_config,
)

app_name = 'transactions'

urlpatterns = [
    # A document from a document is a command: POST /wcapi/<source>/<id>/to_<target>/ (services/convert).

    # Cash operations
    path('cash/gateway-config/', gateway_config, name='gateway_config'),
]
