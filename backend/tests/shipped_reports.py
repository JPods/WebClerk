"""The Reports WebClerk ships, read from the one place they are kept: the bundle files."""
import json
from functools import lru_cache
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=None)
def _rows(bundle):
    data = json.loads((BACKEND / bundle).read_text())
    return data.get('reports') or data['data']['core.Report']


def shipped(bundle='init-bundle.json'):
    return json.loads(json.dumps(_rows(bundle)))


def report(ida, bundle='init-bundle.json'):
    row, = [r for r in shipped(bundle) if r['ida'] == ida]
    return row


def form(ida):
    return report(ida)['config']['form']
