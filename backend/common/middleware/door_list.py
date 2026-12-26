"""Refuse every path that is not a named door (Bill, 2026-12-02).

First in MIDDLEWARE: a request for a path WebClerk does not serve, or for a path only a scanner
asks for (.env, .git, wp-login.php), gets an empty 404 before sessions, auth, logging or the URL
resolver run. No page, no route list, nothing that says what software answered. A web server in
front (tools/deploy/nginx) drops the same paths sooner; this is the cover for an install that
has none.
"""
import logging

from django.http import HttpResponse

from apps.core.services.doors import is_door
from common.client_address import client_address

log = logging.getLogger('webclerk.doors')


class DoorListMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if is_door(request.path):
            return self.get_response(request)
        log.info('refused %s %s from %s', request.method, request.path[:200],
                 client_address(request))
        return HttpResponse(status=404)
