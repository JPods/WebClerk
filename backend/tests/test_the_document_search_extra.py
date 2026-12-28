"""WebClerk installs and starts without jpods-mimic, a private package only the document index uses (I4).
The install stopped at it for anyone without access. Asked for without it, the index refuses and says why."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from common.signing_key import new_key

BACKEND = Path(__file__).resolve().parents[1]
EXTRA = 'requirements-document-search.txt'

#: ``None`` in sys.modules is how Python itself marks a module that may not be imported.
START = '''
import sys; sys.modules['mimic'] = None
import importlib, pkgutil, django; django.setup()
import webclerk3_api.urls, webclerk3_api.wsgi, webclerk3_api.celery
from django.urls import get_resolver; get_resolver().url_patterns
from django.core.management import get_commands, load_command_class
webclerk3_api.celery.app.loader.import_default_modules()
for name, app in get_commands().items():
    if str(app).startswith('apps.'): load_command_class(app, name)
print('STARTED')'''


def test_the_program_its_tasks_and_its_commands_load_without_it():
    env = {**os.environ, 'DEBUG': 'False', 'DATA_SET_KIND': 'live', 'SECRET_KEY': new_key(), 'TRUSTED_PROXY_HOPS': '1',
           'PORTAL_URL': 'https://name.example.test', 'DJANGO_SETTINGS_MODULE': 'webclerk3_api.settings'}
    env.pop('LOCAL_DATABASE_NAME', None)
    run = subprocess.run([sys.executable, '-c', START], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300)
    assert 'STARTED' in run.stdout, run.stderr[-2000:]


@pytest.fixture
def without_it(monkeypatch, settings):
    monkeypatch.setitem(sys.modules, 'mimic', None)
    settings.OLLAMA_BASE_URL = 'http://llm.test:11434'


@pytest.mark.django_db
def test_the_index_refuses_before_it_empties_anything_and_says_what_to_install(without_it):
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from apps.ai_assistant.models import DocChunk
    from apps.ai_assistant.services import embeddings
    kept = DocChunk.objects.create(collection='webclerk', doc_id='a', chunk_index=0, content='x', content_hash='h',
                                   metadata={}, embedding=b'\0\0\0\0', dim=1, embed_model=embeddings.embed_model())
    with pytest.raises(CommandError, match=EXTRA):
        call_command('index_docs', reset=True)
    assert DocChunk.objects.filter(pk=kept.pk).exists()
    with pytest.raises(embeddings.EmbeddingUnavailable, match=EXTRA):
        embeddings.embed_query('how do I create an order')


def test_the_health_page_names_what_is_missing(without_it):
    from apps.ai_assistant import views
    page = next(v for v in vars(views).values() if hasattr(v, '_check_doc_index'))
    found = page()._check_doc_index()
    assert found['ok'] is False and EXTRA in found['hint']


def test_the_installer_and_the_required_list_name_no_private_package():
    required = (BACKEND / 'requirements.txt').read_text() + (BACKEND / 'requirements.lock').read_text()
    installed = [line for line in required.splitlines() if not line.startswith('#')]
    assert not [line for line in installed if re.search(r'git\+|@ |mimic', line)]
    pip = [line for line in (BACKEND.parent / 'install.sh').read_text().splitlines()
           if re.match(r'\s*[^#e].*pip install', line)]
    assert len(pip) == 2 and not [line for line in pip if 'git+' in line or EXTRA in line], pip
    assert re.search(r'^jpods-mimic @ git\+\S+@[0-9a-f]{40}$', (BACKEND / EXTRA).read_text(), re.M)
