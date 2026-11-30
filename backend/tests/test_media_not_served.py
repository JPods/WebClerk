"""MEDIA_ROOT is not served, DEBUG or not (the lead, 2026-11-29): it held copied supplier documents
and old test uploads, reachable by anyone. Item images, the app's static files and the company's
logos still are, each by its own route."""
import importlib

import pytest
from django.test import Client, override_settings
from django.urls import clear_url_caches

pytestmark = pytest.mark.django_db


@pytest.fixture
def debug_urls(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    (tmp_path / 'media' / 'images' / 'item' / 'AF-1').mkdir(parents=True)
    (tmp_path / 'media' / 'images' / 'item' / 'AF-1' / 'documents').mkdir()
    (tmp_path / 'media' / 'images' / 'item' / 'AF-1' / 'documents' / 'spec.pdf').write_bytes(b'%PDF copied')
    (tmp_path / 'media' / 'static' / 'uploads').mkdir(parents=True)
    (tmp_path / 'media' / 'static' / 'uploads' / 'old.txt').write_bytes(b'old upload')
    (tmp_path / 'media' / 'company' / 'logos').mkdir(parents=True)
    (tmp_path / 'media' / 'company' / 'logos' / 'logo.png').write_bytes(b'\x89PNG logo')
    (tmp_path / 'media' / 'company' / 'notes.txt').write_bytes(b'not a logo')
    with override_settings(DEBUG=True):
        import webclerk3_api.urls as urls
        importlib.reload(urls)
        clear_url_caches()
        yield Client()
    importlib.reload(urls)
    clear_url_caches()


@pytest.mark.parametrize('path', ['/media/images/item/AF-1/documents/spec.pdf', '/media/static/uploads/old.txt',
                                  '/media/company/notes.txt', '/media/company/logos/../notes.txt'])
def test_nothing_under_media_is_served(debug_urls, path):
    assert debug_urls.get(path).status_code == 404


def test_the_company_logo_is_served_from_its_own_route(debug_urls):
    response = debug_urls.get('/media/company/logos/logo.png')
    assert response.status_code == 200 and b''.join(response.streaming_content) == b'\x89PNG logo'
    assert debug_urls.get('/media/company/logos/missing.png').status_code == 404


def test_item_images_and_static_files_still_serve(debug_urls, settings):
    from pathlib import Path
    assert debug_urls.get('/wcapi/_image/item/AF-1/md.jpg').status_code in (200, 302)
    static_dir = Path(settings.STATICFILES_DIRS[0])
    some = next((p for p in static_dir.rglob('*') if p.is_file()), None)
    if some is not None:
        assert debug_urls.get('/static/' + str(some.relative_to(static_dir))).status_code == 200
