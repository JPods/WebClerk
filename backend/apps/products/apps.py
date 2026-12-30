from django.apps import AppConfig


class ProductsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.products'
    def ready(self):  # pragma: no cover
        # Allocate and release: commands on an item (services/inventory/inventory_allocate.py).
        from .services.inventory import inventory_allocate
        inventory_allocate.register()
        # item~value_found: the cost of found stock that came in at 0 (found_stock_cost.py).
        from .services.inventory import found_stock_cost
        found_stock_cost.register()
        # item~publish: an unpublished item released to general view (services/item_publish.py).
        from .services import item_publish
        item_publish.register()
        from .behaviours import register_products
        register_products()
        # serial~issue and serial~return (services/serial/serial_commands.py, 2026-11-29).
        from .services.serial import serial_assign, serial_commands, serial_service
        serial_commands.register()
        serial_service.register()
        serial_assign.register()
        # vendor~to_purchase: a planned purchase to the vendor (services/suggest_purchase.py).
        from .services import suggest_purchase
        suggest_purchase.register()
