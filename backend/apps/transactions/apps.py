from django.apps import AppConfig

class TransactionsConfig(AppConfig):
    name = "apps.transactions"
    label = "transactions"

    def ready(self):
        # Import signal handlers only after apps are loaded
        from . import signals  # noqa: F401

        # The documents' code hooks on every verb (behaviours.py).
        from .behaviours import register_documents
        register_documents()

        # Time: a person's week sheet, and the entries its approval writes (services/time_sheet.py).
        from .services.time_entry import register_time_entry
        from .services.time_sheet import register_time_sheet
        register_time_entry()
        register_time_sheet()
        from .services.time_billing import register_time_billing
        register_time_billing()

        # The cash commands: pay, refund, receive (services/cash/cash_commands.py).
        from .services.cash import cash_commands
        cash_commands.register()

        # An invoice's money: apply_balance by rule (services/cash/invoice_commands.py).
        from .services.cash import invoice_commands
        invoice_commands.register()
        # invoice~credit_memo: the credit memo of an invoice, at the invoice's prices (services/credit_memo.py).
        from .services import credit_memo
        credit_memo.register()
        # Applied money taken back off a document, with a reason (services/cash/unapply_commands.py).
        from .services.cash import unapply_commands
        unapply_commands.register()

        # A sale's commission from its customer's reps (services/pricing/commission_compute.py).
        from .services.pricing import commission_compute
        commission_compute.register()

        # Past a customer's credit limit, and who said go on (services/validate_credit.py).
        from .services import validate_credit
        validate_credit.register()

        # Document emails that did not go, for the person who caused them (services/unsent_emails.py).
        from .services import unsent_emails
        unsent_emails.register()
        # A document's email sent because a person asked, from a report (services/email_documents.py).
        from .services import email_documents
        email_documents.register()

        # Production workorders: expand and complete (services/workorder_bom.py).
        from .services import workorder_bom
        workorder_bom.register()
        # The inventory adjustment: its preview (services/inventory_adjustment.py); complete is the workorder's own.
        from .services import inventory_adjustment
        inventory_adjustment.register()

        # Unjournalize: kept, and glaring (services/journal_commands.py, plan §16d).
        from .services import journal_commands
        journal_commands.register()
        # A serialized item's line: its quantity is the count of its serial numbers.
        from .services import line_serials
        line_serials.register()
        from .services import document_lock
        document_lock.register()

        # The journal entry a document makes, before and after it posts (journal_preview.py).
        from .services import journal_preview
        journal_preview.register()
        # A receipt's charges onto its lines, on command (landed_spread.py).
        from .services import landed_spread
        landed_spread.register()

        # order~complete, the first operations writes made door commands (2026-11-29).
        from .services import order_commands
        order_commands.register()

        # package~tracking, package~insure, package~void (services/fulfillment/packages.py).
        from .services.fulfillment import packages
        packages.register_commands()

        # Family 3: <document>~recalc, <line>~recalc, <line>~reprice (services/recalc_commands.py).
        from .services import recalc_commands
        recalc_commands.register()

        # Family 4: project~reassign (services/project_commands.py).
        from .services import project_commands
        project_commands.register()
        # <any>~clone: the copy made through the door (core/services/record_clone.py).
        from apps.core.services import record_clone
        record_clone.register()
        # action~fulfill: units counted against a backorder (fulfillment/fulfillment_backorder.py).
        from .services.fulfillment import fulfillment_backorder
        fulfillment_backorder.register()

        # to_<model>: one engine, one verb per pair on its source (services/convert/convert.py PAIRS).
        from .services.convert import convert
        convert.register()

        # Hard delete only: a journalized or reconciled record refuses deletion.
        # Connected first, so it refuses before the cash door reverses anything.
        from .models import hard_delete
        hard_delete.connect()

        # A customer or vendor with business still open refuses deletion (Bill, 2026-10-25).
        from .services import org_delete_guard
        org_delete_guard.connect()

        # An order with invoices refuses deletion, and an invoice's packages are void when it goes (Q735).
        packages.connect()

        # A document that ends, by any door, gives back what it did (Bill, 2026-12-29).
        from .services import ended
        ended.connect()

        # The cash door: a delete reverses its applications, and a cash Pending is
        # permanent (services/cash/cash_door.py).
        from .services.cash import cash_door
        cash_door.connect()
