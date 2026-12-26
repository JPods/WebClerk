from .currency import Currency  # noqa: F401
from .erosion import Erosion  # noqa: F401
from .gl_account import GlAccount  # noqa: F401
from .gl_journal import GlJournal  # noqa: F401
from .journal_batch import JournalBatch  # noqa: F401
from .ledger import Ledger  # noqa: F401
from .budget import Budget  # noqa: F401
from .term import Term  # noqa: F401
# Every model is imported here, so it is registered when the app's models load. A model that only
# admin.py imported left OrgBase.tax_jurisdiction pointing at a name until autodiscover ran, and the
# first seed_freshstart on a new database failed (browser pass 2026-12-26, defect 2).
from .tax_jurisdiction import TaxJurisdiction  # noqa: F401
from .audit import Audit  # noqa: F401
