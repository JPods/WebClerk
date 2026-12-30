"""The help entry for the Enter Cash dialog pointed at AddCashModal.tsx, which was replaced by AddCashDialog.tsx
(2026-12-29). Its name is unchanged: seed_help_alice keys the Document by it (ida help-alice-addcashmodal), so a
new name would leave the old record beside a new one."""
from pathlib import Path

from apps.core.management.commands import seed_help_alice

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend' / 'src'


def test_the_entry_points_at_the_dialog_the_button_opens():
    source = Path(seed_help_alice.__file__).read_text()
    assert 'AddCashModal.tsx\'' not in source
    path = 'apps/transactions/components/AddCashDialog.tsx'
    assert f"'source': '{path}'" in source and (FRONTEND / path).is_file()
    assert "'description': 'Enter Cash dialog" in source
    assert ": 'Enter Cash'}" in (FRONTEND / path).read_text()
