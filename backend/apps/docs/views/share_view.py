"""The one door a private document link opens: /wcapi/_shared/ (services/share_links.py).

GET   a small page with an Open button. The same page for everyone: the server is not told the
      token, so a mail scanner that opens the address learns nothing and uses nothing.
POST  {token}, sent by that button: the document, through the same checks as a signed-in
      download (upload_view.file_response), or one plain answer. Expired, cancelled, used up,
      made by someone since made inactive, unknown and held all read the same; which it was is in the Log.

No login is read here: a signed-in person who opens a link is a visitor like any other.
"""
from __future__ import annotations

import secrets

from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.utils.html import escape
from django.views.decorators.debug import sensitive_post_parameters
from rest_framework.exceptions import ParseError, Throttled, UnsupportedMediaType
from rest_framework.parsers import FormParser
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.docs.services import share_links
from apps.docs.views.upload_view import FileRefused, file_response, log_download

GONE = 'This link is no longer available.'
GONE_MORE = 'Ask the person who sent it for a new one.'
#: A stored SVG shown as a page of its own may draw, and nothing else (as for the company's logos).
SVG_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"

_STYLE = ('body{font:17px/1.5 system-ui,sans-serif;margin:15vh auto;max-width:26rem;padding:0 1rem;'
          'text-align:center;color:#212529;background:#fff}button{font:inherit;padding:.6rem 2rem;'
          'border:0;border-radius:6px;background:#1d4ed8;color:#fff;cursor:pointer}'
          'button:disabled{opacity:.5}')
_OPEN = ('<h1 id="h">A document has been shared with you</h1><p id="who">%s</p>'
         '<form id="f" method="post" action="" hidden><input type="hidden" name="token" id="t">'
         '<button id="b">Open</button></form><noscript><p>Turn on JavaScript to open it.</p></noscript>')
_GONE = f'<h1>{GONE}</h1><p>{GONE_MORE}</p>'
#: The token is read from after the '#'. The button rests a moment, so a double press opens once.
_SCRIPT = ("var f=document.getElementById('f'),t=document.getElementById('t'),b=document.getElementById('b');"
           "function r(){t.value=location.hash.slice(1);f.hidden=!t.value;"
           f"h.textContent=t.value?h0:'{GONE}';w.textContent=t.value?w0:'{GONE_MORE}'}}"
           "var h=document.getElementById('h'),w=document.getElementById('who'),h0=h.textContent,w0=w.textContent;r();addEventListener('hashchange',r);"
           "f.addEventListener('submit',function(){setTimeout(function(){b.disabled=true},0);"
           "setTimeout(function(){b.disabled=false},4000)});"
           "addEventListener('pageshow',function(){b.disabled=false})")


def _guard(response):
    """On every answer: kept by no cache, listed by no search engine, sniffed by no browser."""
    response['Cache-Control'] = 'no-store, private'
    response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Referrer-Policy'] = 'no-referrer'
    return response


def _page(body: str, status: int = 200, script: str = ''):
    nonce = secrets.token_urlsafe(16)
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Shared document</title>'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex"><meta name="referrer" content="no-referrer">'
            f'<style nonce="{nonce}">{_STYLE}</style></head><body>{body}'
            + (f'<script nonce="{nonce}">{script}</script>' if script else '') + '</body></html>')
    response = HttpResponse(html, status=status, content_type='text/html; charset=utf-8')
    response['Content-Security-Policy'] = (f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                                           "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    return _guard(response)


def gone():
    return _page(_GONE, status=404)


class SharedLinkThrottle(ScopedRateThrottle):
    """Per visitor address, as the public inquiry counts it: the page and each opening, good or not."""

    def get_ident(self, request):
        from apps.core.views.inquiry_view import _client_ip
        return _client_ip(request)


@method_decorator(sensitive_post_parameters('token'), name='dispatch')
class SharedDocumentView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [FormParser]
    throttle_classes = [SharedLinkThrottle]
    throttle_scope = 'shared_link'
    http_method_names = ['get', 'head', 'post']

    def perform_content_negotiation(self, request, force=False):
        return super().perform_content_negotiation(request, force=True)      # a page, whatever is asked for

    def handle_exception(self, exc):
        if isinstance(exc, Throttled):
            response = _page('<h1>Too many tries</h1><p>Wait a minute, then open the link again.</p>', status=429)
            response['Retry-After'] = str(int(exc.wait or 60) + 1)
            return response
        if isinstance(exc, (ParseError, UnsupportedMediaType)):
            return gone()
        return super().handle_exception(exc)

    def get(self, request):
        from apps.core.services.company_profile import company_config
        name = company_config('company').get('name') or ''
        return _page(_OPEN % (escape(f'From {name}.') if name else ''), script=_SCRIPT)

    def post(self, request):
        link = share_links.find(str(request.data.get('token') or ''))
        if link is None:
            log_download(request, None, False, 'link_unknown')
            return gone()
        doc = link.document
        state = share_links.state(link)
        if state != 'active':
            log_download(request, doc, False, 'link_' + state, link_id=link.pk)
            return gone()
        try:
            response = file_response(doc)
        except FileRefused as refused:
            log_download(request, doc, False, refused.code, refused.message, link_id=link.pk)
            return gone()
        if not share_links.count_opening(link):               # cancelled or used up since it was read
            stream = getattr(response, 'file_to_stream', None)
            if stream is not None:
                stream.close()               # the file only: response.close() would end the request's connection
            log_download(request, doc, False, 'link_closed', link_id=link.pk)
            return gone()
        log_download(request, doc, True, link_id=link.pk)
        if (doc.mime_type or '').lower() == 'image/svg+xml':
            response['Content-Security-Policy'] = SVG_CSP
        return _guard(response)
