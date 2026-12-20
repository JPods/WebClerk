"""What each document's lines hold, as the save door reads it, written for the browser's tests.

A new purchase line was refused: the line card sent every line a `price`, and only quote, order and
invoice lines have one (2026-12-19). The vitest tests of what a line sends read this file, so they
check against the models' own fields and not a list typed beside them.

    WC_LINE_FIXTURE_WRITE=1 pytest tests/test_line_leaves_fixture.py     # regenerate the fixture
"""
import json
import os
from pathlib import Path

from apps.core.services.field_leaves import model_leaves

FIXTURE = (Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'apps' / 'transactions'
           / 'utils' / '__tests__' / 'fixtures' / 'line_leaves.json')
DOCUMENTS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'requisition', 'workorder')


def test_the_browsers_list_of_line_fields_is_the_models():
    leaves = {doc: {p[len('lines.'):] for p in model_leaves(doc)['leaves'] if p.startswith('lines.')}
              for doc in DOCUMENTS}
    every = set.intersection(*leaves.values())
    answer = {'every': sorted(every), **{doc: sorted(leaves[doc] - every) for doc in DOCUMENTS}}
    if os.environ.get('WC_LINE_FIXTURE_WRITE'):
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(answer, indent=1) + '\n')
    assert json.loads(FIXTURE.read_text()) == answer, 'regenerate it: WC_LINE_FIXTURE_WRITE=1'
