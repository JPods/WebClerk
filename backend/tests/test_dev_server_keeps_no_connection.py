"""The development server does not keep database connections between requests.

Browser pass 2026-12-26, defect 10: the back end gathered idle Postgres connections (13, 23, 36 as
the pass went on) until a list of fifty thumbnails found the server's 100 used up and answered 500.
runserver keeps one thread, and so one database connection, for every kept-alive connection from
the browser or the proxy; with CONN_MAX_AGE above 0 nothing closes them while their thread idles.
"""
from django.conf import settings

from common.this_database import connection_age


def test_runserver_closes_each_connection_when_its_request_ends():
    assert connection_age(['manage.py', 'runserver']) == 0
    assert connection_age(['manage.py', 'runserver', '127.0.0.1:8010', '--noreload']) == 0


def test_a_worker_of_a_production_server_keeps_its_connection():
    assert connection_age(['/srv/webclerk3/bin/gunicorn', 'webclerk3_api.wsgi']) == 600
    assert connection_age(['manage.py', 'migrate']) == 600
    assert connection_age(['celery', '-A', 'webclerk3_api', 'worker']) == 600


def test_every_database_takes_its_age_from_the_one_rule():
    """No alias spells a number of its own: one that did would pile up under runserver again."""
    import pathlib
    text = (pathlib.Path(settings.BASE_DIR) / 'webclerk3_api' / 'settings.py').read_text()
    spelled = [line.strip() for line in text.splitlines() if "'CONN_MAX_AGE'" in line]
    assert spelled and all(line == "'CONN_MAX_AGE': connection_age(sys.argv)," for line in spelled), spelled


def _idle_after_kept_alive_requests(live_server, how_many=8):
    """Open ``how_many`` kept-alive connections to the threaded development server, make one
    request on each that reads the database, and count the server's idle database connections
    while the browser's connections are still open."""
    import http.client
    import time
    from urllib.parse import urlparse
    from django.db import connection
    where = urlparse(live_server.url)
    from django.test import Client
    from apps.core.models import Contact
    from tests.utils import sign_in
    person = Contact.objects.create(email='kept-alive@example.fake', role='admin')
    signed_in = sign_in(Client(), person).defaults['HTTP_AUTHORIZATION']
    browsers = [http.client.HTTPConnection(where.hostname, where.port, timeout=30) for _ in range(how_many)]
    try:
        for browser in browsers:
            browser.request('GET', '/wcapi/contact/?page_size=1',
                            headers={'Authorization': signed_in, 'Connection': 'keep-alive'})
            answer = browser.getresponse()
            answer.read()
            assert answer.status == 200, answer.status              # a list: it read the database
        time.sleep(0.5)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from pg_stat_activity where datname = current_database() "
                           "and pid <> pg_backend_pid() and state = 'idle'")
            return cursor.fetchone()[0]
    finally:
        for browser in browsers:
            browser.close()


import pytest  # noqa: E402


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('age, left_behind', [(connection_age(['manage.py', 'runserver']), 0),
                                              (connection_age(['gunicorn']), 8)])
def test_the_threaded_server_leaves_a_connection_per_browser_connection_only_when_they_are_kept(
        live_server, settings, age, left_behind):
    """The cause, measured: Django's threaded server (runserver's, and this test's live server)
    with eight kept-alive browser connections. With the age runserver now gets, none of its
    database connections outlives its request; with a production worker's age all eight do."""
    databases = {**settings.DATABASES, 'default': {**settings.DATABASES['default'], 'CONN_MAX_AGE': age}}
    settings.DATABASES = databases
    from django.db import connections
    connections['default'].settings_dict['CONN_MAX_AGE'] = age
    assert _idle_after_kept_alive_requests(live_server) == left_behind
