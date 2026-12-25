"""The Content-Security-Policy on every answer the server itself sends (D3-01, S1-006; 2026-12-25).

An answer under /wcapi/ is data, or a page that only shows something (a report, a parade preview):
it may draw itself and load this site's pictures, and nothing in it runs. A page that needs more
sends its own policy, which is kept (docs/views/share_view.py). Pages outside /wcapi/ (the admin
when it is switched on, the standalone tools) have scripts of their own and get the frame rule only.

nosniff is Django's SecurityMiddleware (SECURE_CONTENT_TYPE_NOSNIFF, on by default). The React app's
own pages are served by nginx, which sends their policy.
"""

HEADER = 'Content-Security-Policy'
FRAME = "frame-ancestors 'self'"           # as X_FRAME_OPTIONS: the app frames its own pages
API = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; "
       f"form-action 'none'; {FRAME}")


class ContentPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if HEADER not in response:
            # A browser's own PDF viewer is a page it builds from the answer: default-src stops it.
            is_pdf = response.get('Content-Type', '').startswith('application/pdf')
            response[HEADER] = API if request.path.startswith('/wcapi/') and not is_pdf else FRAME
        return response
