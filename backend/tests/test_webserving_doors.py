"""WebServing: the dead registration routes are gone; search never fetches a private or
redirected target (security audit M1, Bill 2026-11-29).

register/heartbeat/stats imported a model that does not exist (RegisteredInstance) and answered
every anonymous call with a 500. Search is public and fetches each store's api_url: it followed
redirects and fetched any host, so a store record pointed inward made this server reach its own
network for an anonymous caller.
"""
from unittest import mock

import pytest
from django.urls import Resolver404, resolve

from apps.webserving import services


@pytest.mark.parametrize('path', ['/wcapi/webserving/register/', '/wcapi/webserving/heartbeat/',
                                  '/wcapi/webserving/stats/'])
def test_the_dead_routes_are_gone(path):
    try:
        match = resolve(path)
    except Resolver404:
        return
    assert 'webserving' not in match.func.__module__


def test_search_stays_public():
    assert resolve('/wcapi/webserving/search/').func.view_class.__name__ == 'SearchView'


def _addr(ip):
    return [(2, 1, 6, '', (ip, 443))]


@pytest.mark.parametrize('url,ip', [
    ('https://store.example/wcapi', '127.0.0.1'),
    ('https://store.example/wcapi', '10.1.2.3'),
    ('https://store.example/wcapi', '192.168.1.5'),
    ('https://store.example/wcapi', '169.254.169.254'),
    ('https://store.example/wcapi', '::1'),
    ('https://store.example/wcapi', '0.0.0.0'),
])
def test_a_private_target_is_refused(url, ip):
    with mock.patch('socket.getaddrinfo', return_value=_addr(ip)):
        assert services.target_refusal(url)


@pytest.mark.parametrize('url', ['http://store.example/wcapi', 'file:///etc/passwd', 'ftp://x/', 'https:///nohost'])
def test_only_https_with_a_host(url):
    assert services.target_refusal(url)


def test_a_public_https_target_passes():
    with mock.patch('socket.getaddrinfo', return_value=_addr('93.184.216.34')):
        assert services.target_refusal('https://store.example/wcapi') is None


def test_search_does_not_fetch_a_refused_target_and_does_not_follow_redirects():
    instance = {'api_url': 'https://store.example/wcapi', 'id': 1}
    with mock.patch.object(services, '_is_local_instance', return_value=False), \
         mock.patch('socket.getaddrinfo', return_value=_addr('10.0.0.8')), \
         mock.patch.object(services.httpx, 'Client') as client:
        out = services.query_instance_inventory(instance, 'bolt')
    assert not client.called and out['error'] == 'refused target' and out['items'] == []

    with mock.patch.object(services, '_is_local_instance', return_value=False), \
         mock.patch.object(services, '_get_retail_layout', return_value=[]), \
         mock.patch('socket.getaddrinfo', return_value=_addr('93.184.216.34')), \
         mock.patch.object(services.httpx, 'Client') as client:
        client.return_value.__enter__.return_value.get.return_value.json.return_value = {'results': []}
        services.query_instance_inventory(instance, 'bolt')
    assert client.call_args.kwargs.get('follow_redirects') is False
