"""
Accounts views — report endpoints.
"""
from datetime import date

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsStaffRole
from common.api_responses import api_response

from apps.accounts.services.aged_receivables import (
    aged_receivables_report,
    customer_statement,
    readable_customer_ids,
)
from apps.core.services.door import Actor


def _not_found(customer_id):
    """A customer the caller may not read answers like one that does not exist."""
    return api_response(success=False, status_code=404, message='Customer not found',
                        error={'code': 'not_found', 'details': {'customer_id': customer_id}})


class AgedReceivablesView(APIView):
    """Aged receivables report data.

    GET /wcapi/reports/aged_receivables/
    GET /wcapi/reports/aged_receivables/?customer_id=42
    GET /wcapi/reports/aged_receivables/?as_of=2026-07-31

    Only the customers whose receivables the caller's role shows them (readable_customer_ids).
    """
    permission_classes = [IsStaffRole]

    def get(self, request):
        as_of_str = request.query_params.get('as_of')
        customer_id = request.query_params.get('customer_id')

        as_of = None
        if as_of_str:
            try:
                as_of = date.fromisoformat(as_of_str)
            except ValueError:
                return Response(
                    {'detail': 'Invalid date format. Use YYYY-MM-DD.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        customer_ids = None
        if customer_id:
            try:
                customer_ids = [int(customer_id)]
            except ValueError:
                return Response(
                    {'detail': 'Invalid customer_id.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        readable = readable_customer_ids(Actor.from_request(request))
        if readable is not None:
            if customer_ids is None:
                customer_ids = readable
            elif customer_ids[0] not in readable:
                return _not_found(customer_ids[0])

        try:
            report = aged_receivables_report(as_of_date=as_of, customer_ids=customer_ids)
        except ValueError as e:                 # names the company setting the report needs
            return api_response(success=False, status_code=400, message=str(e))
        from apps.core.services import report_use
        rows = next((report.get(k) for k in ('rows', 'customers', 'results') if isinstance(report, dict)
                     and isinstance(report.get(k), list)), [])
        report_use.record(report_use.report_named('aged_receivables'), request.user, output='report',
                          model='customer', count=len(rows), ids=customer_ids or [],
                          filters={'as_of': as_of_str, 'customer_id': customer_id}, key='aged_receivables')
        return Response(report)


class CustomerStatementView(APIView):
    """Single customer statement data.

    GET /wcapi/reports/statement/<customer_id>/
    GET /wcapi/reports/statement/<customer_id>/?as_of=2026-07-31

    For a customer whose receivables the caller's role shows them (readable_customer_ids).
    """
    permission_classes = [IsStaffRole]

    def get(self, request, customer_id):
        as_of_str = request.query_params.get('as_of')

        as_of = None
        if as_of_str:
            try:
                as_of = date.fromisoformat(as_of_str)
            except ValueError:
                return Response(
                    {'detail': 'Invalid date format. Use YYYY-MM-DD.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            cid = int(customer_id)
        except ValueError:
            return Response(
                {'detail': 'Invalid customer_id.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        readable = readable_customer_ids(Actor.from_request(request))
        if readable is not None and cid not in readable:
            return _not_found(cid)

        try:
            report = customer_statement(cid, as_of_date=as_of)
        except ValueError as e:                 # names the company setting the report needs
            return api_response(success=False, status_code=400, message=str(e))
        from apps.core.services import report_use
        report_use.record(report_use.report_named('statement'), request.user, output='report',
                          model='customer', count=1, ids=[cid], filters={'as_of': as_of_str},
                          key='statement')
        return Response(report)
