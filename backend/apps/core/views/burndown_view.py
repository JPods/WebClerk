"""Burndown API endpoint — returns sprint burndown data."""

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from apps.core.services.action_burndown import calculate_burndown
from apps.core.services.door import Actor
from common.api_responses import api_response


class BurndownView(APIView):
    """A project's burndown, for someone who may see the project: built from that project and
    those of its Actions the caller's role shows them (S2-008)."""
    permission_classes = [IsAuthenticated]

    def get(self, request, project_id):
        data = calculate_burndown(project_id, Actor.from_request(request))
        if "error" in data:
            return api_response(success=False, status_code=404, message=data["error"],
                                error={"code": "not_found", "details": {"project_id": project_id}})
        return Response({"status": "success", "data": data})
