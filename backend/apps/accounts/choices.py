"""Default choice lists for the accounts domain.

These enumerations seed tenant-level settings and keep model defaults
coordinated without hard-coding lists in multiple places. Service teams can
extend or replace them per tenant when synchronizing settings records.
"""

from typing import Final, Tuple

Choice = Tuple[str, str]
ChoiceList = Tuple[Choice, ...]

GL_ACCOUNT_TYPE_CHOICES: Final[ChoiceList] = (
    # The type says which statement an account is on and which side increases it (its
    # normal balance) — chart.NORMAL_BALANCE. A contra account sits with the accounts it
    # reduces and carries the opposite balance.
    ("", "Unspecified"),
    ("asset", "Asset"),
    ("contra-asset", "Contra Asset"),
    ("liability", "Liability"),
    ("equity", "Equity"),
    ("contra-equity", "Contra Equity"),
    ("revenue", "Revenue"),
    ("contra-revenue", "Contra Revenue"),
    ("cost-of-sales", "Cost of Sales"),
    ("expense", "Expense"),
    ("other-income", "Other Income"),
    ("other-expense", "Other Expense"),
)

# The category is the statement section an account is reported under, in statement
# order — chart.SECTIONS.
GL_ACCOUNT_CATEGORY_CHOICES: Final[ChoiceList] = (
    ("cash", "Cash & Bank"),
    ("receivables", "Receivables"),
    ("inventory", "Inventory"),
    ("other-current-assets", "Prepaid & Other Current Assets"),
    ("fixed-assets", "Property & Equipment"),
    ("current-liabilities", "Current Liabilities"),
    ("long-term-liabilities", "Long-Term Liabilities"),
    ("equity", "Equity"),
    ("revenue", "Revenue"),
    ("cost-of-sales", "Cost of Sales"),
    ("operating-expenses", "Operating Expenses"),
    ("other", "Other Income & Expense"),
)

# used_for: how the account is used. The role words (cash, receivables, ...)
# are what the chart actually stores; posting/reporting are the general cases.
# The model validates on save, so a stored value missing here blocks every edit.
GL_ACCOUNT_USAGE_CHOICES: Final[ChoiceList] = (
    ("posting", "Posting"),
    ("reporting", "Reporting (computed, never posted)"),
    ("cash", "Cash"),
    ("receivables", "Receivables"),
    ("payables", "Payables"),
    ("inventory", "Inventory"),
    ("sales", "Sales"),
    ("discounts", "Discounts"),
    ("cogs", "Cost of Goods Sold"),
    ("expense", "Expense"),
    ("tax", "Tax"),
    ("consolidation", "Consolidation"),
    ("other", "Other"),
)

GL_JOURNAL_SOURCE_CHOICES: Final[ChoiceList] = (
    ("manual", "Manual Entry"),
    ("import", "Imported"),
    ("automation", "Automation"),
    ("adjustment", "Adjustment"),
    ("integration", "Integration"),
)

GL_JOURNAL_TYPE_CHOICES: Final[ChoiceList] = (
    ("", "Unspecified"),
    ("general", "General"),
    ("sales", "Sales"),
    ("purchase", "Purchase"),
    ("payroll", "Payroll"),
    ("inventory", "Inventory"),
    ("other", "Other"),
)

EROSION_CATEGORY_CHOICES: Final[ChoiceList] = (
    ("margin", "Margin Erosion"),
    ("discount", "Discount Given"),
    ("fx-loss", "Currency / FX Loss"),
    ("late-payment", "Late Payment Carrying Cost"),
    ("return-credit", "Return / Credit"),
    ("rework", "Rework / Warranty"),
    ("shipping", "Shipping / Freight"),
    ("bad-debt", "Bad Debt Write-Off"),
    ("price-override", "Price Override"),
    ("other", "Other"),
)

EROSION_SOURCE_MODEL_CHOICES: Final[ChoiceList] = (
    ("quote", "Quote"),
    ("order", "Order"),
    ("invoice", "Invoice"),
    ("purchase", "Purchase"),
    ("cash", "Cash"),
    ("credit_memo", "Credit Memo"),
    ("action", "Action"),
    ("question_answer", "Question / Answer"),
)

LEDGER_SOURCE_CHOICES: Final[ChoiceList] = (
    ("invoice", "Invoice"),
    ("cash", "Cash"),
    ("journal", "Journal Entry"),
    ("adjustment", "Adjustment"),
    ("import", "Imported"),
    ("other", "Other"),
)

LEDGER_MODEL_CHOICES: Final[ChoiceList] = (
    ("invoice", "Invoice"),
    ("credit_memo", "Credit Memo"),
    ("debit_memo", "Debit Memo"),
    ("purchase", "Purchase"),
    ("cash", "Cash"),
    ("other", "Other"),
)

TAX_SERVICE_PROVIDER_CHOICES: Final[ChoiceList] = (
    ("", "Unspecified"),
    ("avalara", "Avalara"),
    ("taxjar", "TaxJar"),
    ("vertex", "Vertex"),
    ("custom", "Custom"),
)
