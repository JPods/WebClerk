"""
PDF report rendering service for WebClerk3.

Renders the 239 report definitions stored in the ``reports`` table as PDF
documents via WeasyPrint.  Eight built-in HTML templates cover the most
common commerce documents; reports whose ``data.template`` key does not
match a built-in fall back to a generic table layout.

Public API
----------
render_report(report_name, model_name, record_id, filters, fmt)
    → dict  {pdf_bytes, filename, pages}

get_available_reports(model_name)
    → list[dict]

render_report_action(report_name, model_name, record_id, filters, fmt)
    → dict  metadata only (for manage endpoint)
"""
from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.apps import apps as django_apps
from django.db.models import Q
from django.utils.html import conditional_escape

from apps.core.services import select_lists
from apps.core.services.door import Refused

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _money(val) -> str:
    """Format a numeric value as currency string."""
    try:
        v = Decimal(str(val))
        return f"${v:,.2f}"
    except Exception:
        return _safe(val)


def _qty(val) -> str:
    try:
        v = Decimal(str(val))
        if v == int(v):
            return str(int(v))
        return f"{v:,.2f}"
    except Exception:
        return _safe(val)


def _date_str(epoch_ms) -> str:
    """Convert epoch-millisecond int to YYYY-MM-DD string."""
    if not epoch_ms:
        return ""
    try:
        ts = int(epoch_ms) / 1000
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return _safe(epoch_ms)


def _safe(val, default="") -> str:
    """A stored value as HTML text. The one place a value becomes markup's text, for every layout
    here and in parade_preview_view (S2-104): a value set in a page any other way is a defect.
    Escaping twice is harmless: what comes out is marked safe and passes through unchanged."""
    if val is None:
        return default
    return conditional_escape(val if isinstance(val, str) else str(val))


def _safe_lines(val) -> str:
    """A stored value of several lines, its line ends drawn."""
    return _safe(val).replace("\n", "<br>")


def pdf_document(html: str):
    """The page laid out by WeasyPrint (.write_pdf(), .pages). Every PDF is made here.

    The engine is given a fetcher that opens nothing: with none it makes its own, which reads local
    files (file:) and any network address, and a page can name either in an image, a style sheet or
    an attachment. No layout needs one; a picture is set in the page as a data: address."""
    import weasyprint
    from weasyprint.urls import URLFetcher
    return weasyprint.HTML(string=html, url_fetcher=URLFetcher(allowed_protocols=("data",))).render()


def _address_text(address) -> str:
    """One line from an address as the models store it: text as it is; a structured address
    (street1, street2, city, state, zip) joined; anything else empty."""
    if isinstance(address, str):
        return address.strip()
    if not isinstance(address, dict):
        return ''
    city_line = ' '.join(p for p in [', '.join(p for p in [address.get('city') or '', address.get('state') or ''] if p),
                                      address.get('zip') or address.get('postal_code') or ''] if p)
    return ', '.join(p for p in [address.get('street1') or address.get('street') or '',
                                 address.get('street2') or '', city_line] if p)


def _get_company_info() -> Dict[str, str]:
    """The company as the templates print it: the company profile's config.company, its values as
    text, HTML-escaped (2026-11-29). It took the first Setting named like "company" and used its
    whole config, where top-level email is the SMTP block, a dict, and the company's address is
    structured: every template sharing the header raised a TypeError on wc_demo."""
    from apps.core.services.company_profile import company_config
    company = company_config('company')
    if not isinstance(company, dict):
        company = {}
    def text(value) -> str:
        return _safe(value.strip()) if isinstance(value, str) else ''
    return {
        'name': text(company.get('name') or company.get('legal_name') or ''),
        'address': _safe(company.get('address_full') if isinstance(company.get('address_full'), str)
                         and company.get('address_full') else _address_text(company.get('address'))),
        'phone': text(company.get('phone')),
        'email': text(company.get('email')),
        'website': text(company.get('website')),
    }


def _get_model_class(model_name: str):
    """Resolve a model class from a slug using the wcapi registry."""
    try:
        from apps.core.constants.model_registry import get_model
        return get_model(model_name)
    except Exception:
        return None


def _get_line_model(model_name: str):
    """Given 'invoice', return the InvoiceLine model if it exists."""
    line_key = f"{model_name}_line"
    cls = _get_model_class(line_key)
    if cls:
        return cls
    # Try without underscore
    cls = _get_model_class(f"{model_name}line")
    return cls


def _line_quantities(quantity, shipped_is_active: bool) -> Dict[str, Any]:
    """What a line's quantity prints as. Its keys are active, staged and remaining; the document
    gives active its meaning (base_line_model.default_quantity): ordered on an order, shipped on an
    invoice, purchased on a purchase. An order's shipped quantity is what was packed in the shipment
    (_load_single_record sets it). A line still to ship picks its remaining (fulfillment_ship)."""
    q = quantity if isinstance(quantity, dict) else {}
    active = Decimal(str(q.get("active") or 0))
    remaining = Decimal(str(q.get("remaining") or 0))
    return {
        "qty": active,
        "qty_shipped": active if shipped_is_active else Decimal("0"),
        "qty_to_pick": remaining,
    }


def _extract_line_fields(line) -> Dict[str, Any]:
    """Pull useful display fields from a transaction line record."""
    item_data = getattr(line, "item", None) or {}
    price_data = getattr(line, "price", None) or {}
    cost_data = getattr(line, "cost", None) or {}
    tax_data = getattr(line, "tax", None) or {}
    line_totals = getattr(line, "totals", None) or {}
    physical_data = getattr(line, "physical", None) or {}
    commission_data = getattr(line, "commission", None) or {}

    if isinstance(item_data, dict):
        item_name = item_data.get("name", "") or item_data.get("description", "")
        item_number = item_data.get("ida_item", "")          # a line names its item by ida_item (LineItem)
    else:
        item_name = ""
        item_number = ""

    unit_price = price_data.get("unit", 0) if isinstance(price_data, dict) else 0
    extended = line_totals.get("amount", 0)
    discount_pct = price_data.get("discount_pct", 0) if isinstance(price_data, dict) else 0

    unit_cost = cost_data.get("unit", 0) if isinstance(cost_data, dict) else 0
    extended_cost = line_totals.get("cost", 0)

    tax_amount = line_totals.get("tax", 0)

    weight = physical_data.get("weight", "") if isinstance(physical_data, dict) else ""
    country_of_origin = physical_data.get("country_of_origin", "") if isinstance(physical_data, dict) else ""
    hs_code = physical_data.get("hs_code", "") if isinstance(physical_data, dict) else ""

    comm_rate = commission_data.get("rate", 0) if isinstance(commission_data, dict) else 0
    comm_amount = commission_data.get("amount", 0) if isinstance(commission_data, dict) else 0

    bin_location = item_data.get("bin", "") if isinstance(item_data, dict) else ""

    return {
        "line_id": getattr(line, "pk", None),
        "line_number": getattr(line, "line_number", ""),
        "item_number": item_number,
        "item_name": item_name,
        **_line_quantities(getattr(line, "quantity", None), shipped_is_active=line._meta.model_name == "invoiceline"),
        "unit_price": unit_price,
        "amount": extended,
        "discount_pct": discount_pct,
        "unit_cost": unit_cost,
        "extended_cost": extended_cost,
        "tax_amount": tax_amount,
        "weight": weight,
        "country_of_origin": country_of_origin,
        "hs_code": hs_code,
        "comm_rate": comm_rate,
        "comm_amount": comm_amount,
        "bin_location": bin_location,
    }


# ---------------------------------------------------------------------------
# Data loaders
# ---------------------------------------------------------------------------

def _load_single_record(model_name: str, record_id: int) -> Dict[str, Any]:
    """Load a single record + its lines (if line model exists)."""
    model_cls = _get_model_class(model_name)
    if not model_cls:
        raise ValueError(f"Unknown model: {model_name}")

    record = model_cls.objects.filter(id=record_id).first()
    if not record:
        raise ValueError(f"{model_name} id={record_id} not found")

    data = {
        "record": record,
        "ida": getattr(record, "ida", ""),
        "status": getattr(record, "status", ""),
        "dt_created": _date_str(getattr(record, "dt_created", None)),
        "address_full": getattr(record, "address_full", "") or "",
        "attention": getattr(record, "attention", "") or "",
        "email": getattr(record, "email", "") or "",
        "phone": getattr(record, "phone", "") or "",
        "terms": getattr(record, "terms", "") or "",
        "conditions_description": getattr(record, "conditions_description", "") or "",
        "total": getattr(record, "total", 0) or 0,
        "balance": getattr(record, "balance", 0) or 0,
        "totals": getattr(record, "totals", {}) or {},
        "sell": getattr(record, "sell", {}) or {},
        "cost": getattr(record, "cost", {}) or {},
        "finance": getattr(record, "finance", {}) or {},
        "flow": getattr(record, "flow", {}) or {},
        "source": getattr(record, "source", {}) or {},
        "refs": getattr(record, "refs", {}) or {},
        "metadata": getattr(record, "metadata", {}) or {},
    }

    # Load contact name from refs
    refs = data["refs"]
    if isinstance(refs, dict):
        links = refs.get("links", {})
        if isinstance(links, dict):
            contact_link = links.get("contact", {})
            if isinstance(contact_link, dict):
                data["contact_name"] = contact_link.get("name", "")
            else:
                data["contact_name"] = ""
        else:
            data["contact_name"] = ""
    else:
        data["contact_name"] = ""

    # Load lines
    line_cls = _get_line_model(model_name)
    lines = []
    if line_cls:
        fk_field = f"{model_name}_id"
        filter_kwargs = {fk_field: record_id}
        try:
            line_qs = line_cls.objects.filter(**filter_kwargs).order_by("line_number")
            lines = [_extract_line_fields(ln) for ln in line_qs]
        except Exception as e:
            logger.warning("Failed to load lines for %s/%s: %s", model_name, record_id, e)
    if record._meta.model_name == "order":
        from apps.transactions.services.fulfillment.fulfillment_ship import packed_in_shipment
        packed = packed_in_shipment(record)
        for ln in lines:
            ln["qty_shipped"] = Decimal(str(packed.get(ln["line_id"], 0)))

    data["lines"] = lines
    return data


class ReportRefused(Refused):
    """A report this caller may not run as asked: it would choose rows by, or print, a field
    their role may not view (Q626: refused with the limit named, never printed with a blank).
    A door's refusal (403 field_not_viewable), so every caller answers it the same way."""

    def __init__(self, model_name: str, fields, use: str):
        self.fields = sorted(set(fields))
        self.model_name = model_name
        named = ', '.join(self.fields)
        super().__init__(403, 'field_not_viewable',
                         f'This report is not available to your role: it would {use} {named} on '
                         f'{model_name}, which your role may not view. An admin can add the field to '
                         f"your role's view list.", extra={'fields': self.fields})


#: Columns the generic list never prints.
_LIST_SKIPS = frozenset({"ida", "id", "uuid", "metadata", "refs", "prefs", "actions", "comments", "is_archived",
                         "dt_modified", "version", "security_level", "health_rating"})


def _list_columns(model_cls) -> List[str]:
    """The columns the generic list prints for a model: ida, then its first stored columns."""
    names = ["ida"]
    for f in model_cls._meta.get_fields():
        if f.name not in _LIST_SKIPS and hasattr(f, "column"):
            names.append(f.name)
    return names[:8]


def _load_list_data(model_name: str, filters: Optional[Dict], actor, prints_columns: bool = True) -> List:
    """The rows of a list report: those the caller's role shows them (visible_queryset), chosen
    and printed only by fields the role may view. A report is a list like any other (Q626).
    ``prints_columns``: the generic list will print the model's columns (a report with its own
    text or form prints none of them)."""
    from apps.core.services.field_projection import criteria_paths
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.views.wcapi import NotViewableError, QUERY_WORDS, UnknownFilterError, WCAPIGetView
    model_cls = _get_model_class(model_name)
    if not model_cls:
        raise ValueError(f"Unknown model: {model_name}")
    if actor is None:
        raise ValueError("A list report is run by someone: pass the actor")

    criteria = criteria_paths(actor, model_name)
    # The list read's own parser and check (wcapi._parse_filters): one reading of a filter key.
    # It follows no link to another record's fields, and names what a role may not view.
    door = WCAPIGetView()
    asked = filters or {}
    not_filters = sorted(set(asked) & QUERY_WORDS)
    if not_filters:
        raise UnknownFilterError(model_name, not_filters, {f.name for f in model_cls._meta.get_fields()})
    try:
        parsed = door._parse_filters(asked, model_name, model_cls, criteria)
    except NotViewableError as e:
        raise ReportRefused(model_name, e.keys, 'choose rows by') from e
    printed = [name for name in (_list_columns(model_cls) if prints_columns else [])
               if model_cls._meta.get_field(name).get_internal_type() != 'JSONField']   # a branch prints blank
    hidden = [name for name in printed if not door._may_choose_by(model_name, model_cls, name, criteria)]
    if hidden:
        raise ReportRefused(model_name, hidden, 'print')

    qs = door._apply_filters(visible_queryset(model_name, actor=actor)[1].filter(is_active=True), parsed, model_name)
    return list(qs[:5000])  # Safety cap


# ---------------------------------------------------------------------------
# Base CSS
# ---------------------------------------------------------------------------

_BASE_CSS = """
@page {
    size: letter;
    margin: 0.75in 0.6in;
    @bottom-center {
        content: "Page " counter(page) " of " counter(pages);
        font-size: 8pt;
        color: #888;
    }
}
body {
    font-family: Helvetica, Arial, sans-serif;
    font-size: 10pt;
    color: #222;
    line-height: 1.4;
    margin: 0;
    padding: 0;
}
.header {
    margin-bottom: 18pt;
    border-bottom: 2px solid #333;
    padding-bottom: 8pt;
}
.company-name {
    font-size: 16pt;
    font-weight: bold;
    color: #111;
}
.company-detail {
    font-size: 8pt;
    color: #555;
}
.doc-title {
    font-size: 14pt;
    font-weight: bold;
    margin: 12pt 0 6pt 0;
    color: #333;
}
.doc-number {
    font-size: 11pt;
    color: #555;
    margin-bottom: 10pt;
}
.address-block {
    margin-bottom: 10pt;
    line-height: 1.5;
}
.address-label {
    font-size: 8pt;
    font-weight: bold;
    color: #888;
    text-transform: uppercase;
    margin-bottom: 2pt;
}
.meta-table {
    width: 100%;
    margin-bottom: 12pt;
}
.meta-table td {
    vertical-align: top;
    padding: 2pt 8pt 2pt 0;
}
.meta-label {
    font-weight: bold;
    color: #555;
    font-size: 9pt;
    width: 100pt;
}
table.data-table {
    width: 100%;
    border-collapse: collapse;
    margin: 10pt 0;
}
table.data-table th {
    background: #f0f0f0;
    border-bottom: 2px solid #999;
    padding: 5pt 6pt;
    text-align: left;
    font-size: 9pt;
    font-weight: bold;
    color: #333;
}
table.data-table td {
    border-bottom: 1px solid #ddd;
    padding: 4pt 6pt;
    font-size: 9pt;
}
table.data-table tr:last-child td {
    border-bottom: 2px solid #999;
}
.text-right { text-align: right; }
.text-center { text-align: center; }
.totals-section {
    margin-top: 8pt;
    float: right;
    width: 250pt;
}
.totals-section table {
    width: 100%;
    border-collapse: collapse;
}
.totals-section td {
    padding: 3pt 6pt;
    font-size: 10pt;
}
.totals-section .total-row {
    font-weight: bold;
    font-size: 11pt;
    border-top: 2px solid #333;
}
.footer {
    margin-top: 20pt;
    font-size: 8pt;
    color: #888;
    border-top: 1px solid #ddd;
    padding-top: 6pt;
}
.clearfix::after {
    content: "";
    display: table;
    clear: both;
}
.no-prices .price-col { display: none; }
"""


# ---------------------------------------------------------------------------
# Template: shared header
# ---------------------------------------------------------------------------

def _render_header(company: Dict, doc_title: str, doc_number: str = "",
                   doc_date: str = "") -> str:
    co_name = _safe(company.get("name"))
    co_addr = _safe(company.get("address"))
    co_phone = _safe(company.get("phone"))
    co_email = _safe(company.get("email"))
    detail_parts = [p for p in [co_addr, co_phone, co_email] if p]
    detail_line = " &nbsp;|&nbsp; ".join(detail_parts) if detail_parts else ""

    num_line = ""
    if doc_number:
        num_line = f'<div class="doc-number">#{_safe(doc_number)}'
        if doc_date:
            num_line += f' &nbsp;&mdash;&nbsp; {_safe(doc_date)}'
        num_line += '</div>'

    return f"""
    <div class="header">
        <div class="company-name">{co_name}</div>
        <div class="company-detail">{detail_line}</div>
    </div>
    <div class="doc-title">{_safe(doc_title)}</div>
    {num_line}
    """


# ---------------------------------------------------------------------------
# Template 1: Invoice
# ---------------------------------------------------------------------------

def _template_invoice(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Invoice", data.get("ida", ""),
                            data.get("dt_created", ""))

    totals = data.get("totals", {}) or {}
    subtotal = totals.get("amount", data.get("total", 0))
    tax = totals.get("tax", 0)
    shipping = totals.get("shipping", 0)
    total = totals.get("total", data.get("total", 0))
    balance = data.get("balance", 0)

    addr = _safe_lines(data.get("address_full"))

    rows = ""
    for ln in data.get("lines", []):
        rows += f"""<tr>
            <td>{_safe(ln['item_number'])}</td>
            <td>{_safe(ln['item_name'])}</td>
            <td class="text-right">{_qty(ln['qty'])}</td>
            <td class="text-right">{_money(ln['unit_price'])}</td>
            <td class="text-right">{_money(ln['amount'])}</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td style="width:50%">
            <div class="address-label">Bill To</div>
            <div class="address-block">
                <strong>{_safe(data.get('contact_name'))}</strong><br>
                {_safe(data.get('attention'))}<br>
                {addr}
            </div>
        </td>
        <td>
            <table>
                <tr><td class="meta-label">Terms:</td><td>{_safe(data.get('terms'))}</td></tr>
                <tr><td class="meta-label">Status:</td><td>{_safe(data.get('status'))}</td></tr>
                <tr><td class="meta-label">Phone:</td><td>{_safe(data.get('phone'))}</td></tr>
                <tr><td class="meta-label">Email:</td><td>{_safe(data.get('email'))}</td></tr>
            </table>
        </td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:15%">Item #</th>
            <th>Description</th>
            <th class="text-right" style="width:10%">Qty</th>
            <th class="text-right" style="width:12%">Unit Price</th>
            <th class="text-right" style="width:14%">Extended</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="clearfix">
        <div class="totals-section">
            <table>
                <tr><td>Amount:</td><td class="text-right">{_money(subtotal)}</td></tr>
                <tr><td>Tax:</td><td class="text-right">{_money(tax)}</td></tr>
                <tr><td>Shipping:</td><td class="text-right">{_money(shipping)}</td></tr>
                <tr class="total-row"><td>Total:</td><td class="text-right">{_money(total)}</td></tr>
                <tr><td>Balance Due:</td><td class="text-right">{_money(balance)}</td></tr>
            </table>
        </div>
    </div>

    <div class="footer">
        {_safe(data.get('conditions_description'))}
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 2: Pick List
# ---------------------------------------------------------------------------

def _template_pick_list(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Pick / Pull Request", data.get("ida", ""),
                            data.get("dt_created", ""))

    rows = ""
    for ln in data.get("lines", []):
        rows += f"""<tr>
            <td>{_safe(ln['item_number'])}</td>
            <td>{_safe(ln['item_name'])}</td>
            <td>{_safe(ln['bin_location'])}</td>
            <td class="text-right">{_qty(ln['qty_to_pick'])}</td>
            <td class="text-center" style="width:60pt">&#9744;</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td><span class="meta-label">Order:</span> {_safe(data.get('ida'))}</td>
        <td><span class="meta-label">Customer:</span> {_safe(data.get('contact_name'))}</td>
        <td><span class="meta-label">Date:</span> {_safe(data.get('dt_created'))}</td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:15%">Item #</th>
            <th>Description</th>
            <th style="width:12%">Bin</th>
            <th class="text-right" style="width:10%">Qty</th>
            <th class="text-center" style="width:10%">Picked</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="footer">
        <strong>Picked by:</strong> _________________ &nbsp;&nbsp;
        <strong>Date:</strong> _________________ &nbsp;&nbsp;
        <strong>Checked by:</strong> _________________
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 3: Packing Slip
# ---------------------------------------------------------------------------

def _template_packing_slip(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Packing Slip", data.get("ida", ""),
                            data.get("dt_created", ""))

    addr = _safe_lines(data.get("address_full"))

    rows = ""
    for ln in data.get("lines", []):
        rows += f"""<tr>
            <td>{_safe(ln['item_number'])}</td>
            <td>{_safe(ln['item_name'])}</td>
            <td class="text-right">{_qty(ln['qty'])}</td>
            <td class="text-right">{_qty(ln['qty_shipped'])}</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td style="width:50%">
            <div class="address-label">Ship To</div>
            <div class="address-block">
                <strong>{_safe(data.get('contact_name'))}</strong><br>
                {_safe(data.get('attention'))}<br>
                {addr}
            </div>
        </td>
        <td>
            <table>
                <tr><td class="meta-label">Order #:</td><td>{_safe(data.get('ida'))}</td></tr>
                <tr><td class="meta-label">Date:</td><td>{_safe(data.get('dt_created'))}</td></tr>
                <tr><td class="meta-label">Status:</td><td>{_safe(data.get('status'))}</td></tr>
            </table>
        </td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:15%">Item #</th>
            <th>Description</th>
            <th class="text-right" style="width:12%">Ordered</th>
            <th class="text-right" style="width:12%">Shipped</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="footer">
        <strong>Received by:</strong> _________________ &nbsp;&nbsp;
        <strong>Date:</strong> _________________
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 4: Purchase Order
# ---------------------------------------------------------------------------

def _template_purchase_order(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Purchase Order", data.get("ida", ""),
                            data.get("dt_created", ""))

    addr = _safe_lines(data.get("address_full"))

    # Ship-to from company info
    ship_to = _safe(company.get("address"))

    rows = ""
    total_cost = Decimal("0")
    for ln in data.get("lines", []):
        ext = Decimal(str(ln.get("extended_cost", 0) or 0))
        total_cost += ext
        rows += f"""<tr>
            <td>{_safe(ln['item_number'])}</td>
            <td>{_safe(ln['item_name'])}</td>
            <td class="text-right">{_qty(ln['qty'])}</td>
            <td class="text-right">{_money(ln['unit_cost'])}</td>
            <td class="text-right">{_money(ext)}</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td style="width:50%">
            <div class="address-label">Vendor</div>
            <div class="address-block">
                <strong>{_safe(data.get('contact_name'))}</strong><br>
                {_safe(data.get('attention'))}<br>
                {addr}
            </div>
        </td>
        <td>
            <div class="address-label">Ship To</div>
            <div class="address-block">
                <strong>{_safe(company.get('name'))}</strong><br>
                {ship_to}
            </div>
            <table>
                <tr><td class="meta-label">Terms:</td><td>{_safe(data.get('terms'))}</td></tr>
            </table>
        </td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:15%">Item #</th>
            <th>Description</th>
            <th class="text-right" style="width:10%">Qty</th>
            <th class="text-right" style="width:12%">Unit Cost</th>
            <th class="text-right" style="width:14%">Extended</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="clearfix">
        <div class="totals-section">
            <table>
                <tr class="total-row"><td>Total:</td><td class="text-right">{_money(total_cost)}</td></tr>
            </table>
        </div>
    </div>

    <div class="footer">
        {_safe(data.get('conditions_description'))}
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 5: Order Confirmation
# ---------------------------------------------------------------------------

def _template_order_confirmation(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Order Confirmation", data.get("ida", ""),
                            data.get("dt_created", ""))

    addr = _safe_lines(data.get("address_full"))

    totals = data.get("totals", {}) or {}
    subtotal = totals.get("amount", data.get("total", 0))
    tax = totals.get("tax", 0)
    shipping = totals.get("shipping", 0)
    total = totals.get("total", data.get("total", 0))

    rows = ""
    for ln in data.get("lines", []):
        rows += f"""<tr>
            <td>{_safe(ln['item_number'])}</td>
            <td>{_safe(ln['item_name'])}</td>
            <td class="text-right">{_qty(ln['qty'])}</td>
            <td class="text-right">{_money(ln['unit_price'])}</td>
            <td class="text-right">{_money(ln['amount'])}</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <p>Thank you for your order. Please review the details below:</p>

    <table class="meta-table"><tr>
        <td style="width:50%">
            <div class="address-label">Customer</div>
            <div class="address-block">
                <strong>{_safe(data.get('contact_name'))}</strong><br>
                {_safe(data.get('attention'))}<br>
                {addr}
            </div>
        </td>
        <td>
            <table>
                <tr><td class="meta-label">Order #:</td><td>{_safe(data.get('ida'))}</td></tr>
                <tr><td class="meta-label">Date:</td><td>{_safe(data.get('dt_created'))}</td></tr>
                <tr><td class="meta-label">Terms:</td><td>{_safe(data.get('terms'))}</td></tr>
            </table>
        </td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:15%">Item #</th>
            <th>Description</th>
            <th class="text-right" style="width:10%">Qty</th>
            <th class="text-right" style="width:12%">Unit Price</th>
            <th class="text-right" style="width:14%">Extended</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="clearfix">
        <div class="totals-section">
            <table>
                <tr><td>Amount:</td><td class="text-right">{_money(subtotal)}</td></tr>
                <tr><td>Tax:</td><td class="text-right">{_money(tax)}</td></tr>
                <tr><td>Shipping:</td><td class="text-right">{_money(shipping)}</td></tr>
                <tr class="total-row"><td>Total:</td><td class="text-right">{_money(total)}</td></tr>
            </table>
        </div>
    </div>

    <div class="footer">
        {_safe(data.get('conditions_description'))}
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 6: Commission Report
# ---------------------------------------------------------------------------

def _template_commission_report(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Commission Report", "", "")

    # For commission reports, data['records'] is a list of invoices with commission lines
    records = data.get("records", [])
    filters = data.get("filters", {}) or {}
    period_start = filters.get("period_start", "")
    period_end = filters.get("period_end", "")
    rep_name = filters.get("rep_name", "All Reps")

    rows = ""
    total_sales = Decimal("0")
    total_comm = Decimal("0")

    for rec in records:
        inv_ida = getattr(rec, "ida", "") if hasattr(rec, "ida") else rec.get("ida", "")
        inv_date = _date_str(getattr(rec, "dt_created", None) if hasattr(rec, "dt_created") else rec.get("dt_created"))
        inv_total = Decimal(str(getattr(rec, "total", 0) if hasattr(rec, "total") else rec.get("total", 0) or 0))
        customer = ""
        refs = getattr(rec, "refs", {}) if hasattr(rec, "refs") else rec.get("refs", {})
        if isinstance(refs, dict):
            links = refs.get("links", {})
            if isinstance(links, dict):
                c = links.get("contact", {})
                if isinstance(c, dict):
                    customer = c.get("name", "")

        # Commission data may be in metadata or finance
        finance = getattr(rec, "finance", {}) if hasattr(rec, "finance") else rec.get("finance", {})
        if isinstance(finance, dict):
            comm_amt = Decimal(str(finance.get("commission", 0) or 0))
        else:
            comm_amt = Decimal("0")

        total_sales += inv_total
        total_comm += comm_amt

        rows += f"""<tr>
            <td>{_safe(inv_ida)}</td>
            <td>{inv_date}</td>
            <td>{_safe(customer)}</td>
            <td class="text-right">{_money(inv_total)}</td>
            <td class="text-right">{_money(comm_amt)}</td>
        </tr>"""

    eff_rate = (total_comm / total_sales * 100) if total_sales else Decimal("0")

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td><span class="meta-label">Rep:</span> {_safe(rep_name)}</td>
        <td><span class="meta-label">Period:</span> {_safe(period_start)} &mdash; {_safe(period_end)}</td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:12%">Invoice #</th>
            <th style="width:12%">Date</th>
            <th>Customer</th>
            <th class="text-right" style="width:14%">Sales</th>
            <th class="text-right" style="width:14%">Commission</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="clearfix">
        <div class="totals-section">
            <table>
                <tr><td>Total Sales:</td><td class="text-right">{_money(total_sales)}</td></tr>
                <tr><td>Total Commission:</td><td class="text-right">{_money(total_comm)}</td></tr>
                <tr class="total-row"><td>Effective Rate:</td><td class="text-right">{eff_rate:.2f}%</td></tr>
            </table>
        </div>
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 7: Statement
# ---------------------------------------------------------------------------

def _template_statement(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Statement of Account", "", "")

    contact_name = data.get("contact_name", "")
    addr = _safe_lines(data.get("address_full"))
    as_of = data.get("as_of_date", datetime.now(tz=timezone.utc).strftime("%Y-%m-%d"))

    # For statements, data['invoices'] is a list of open invoices
    invoices = data.get("invoices", [])
    cash_entries = data.get("cash_entries", [])

    inv_rows = ""
    total_balance = Decimal("0")
    current = Decimal("0")
    over_30 = Decimal("0")
    over_60 = Decimal("0")
    over_90 = Decimal("0")

    for inv in invoices:
        inv_ida = getattr(inv, "ida", "") if hasattr(inv, "ida") else inv.get("ida", "")
        inv_date = _date_str(getattr(inv, "dt_created", None) if hasattr(inv, "dt_created") else inv.get("dt_created"))
        inv_total = Decimal(str(getattr(inv, "total", 0) if hasattr(inv, "total") else inv.get("total", 0) or 0))
        inv_balance = Decimal(str(getattr(inv, "balance", 0) if hasattr(inv, "balance") else inv.get("balance", 0) or 0))
        inv_terms = getattr(inv, "terms", "") if hasattr(inv, "terms") else inv.get("terms", "")

        total_balance += inv_balance

        # Aging bucket (simple: based on dt_created)
        age_days = 0
        dt_c = getattr(inv, "dt_created", None) if hasattr(inv, "dt_created") else inv.get("dt_created")
        if dt_c:
            try:
                created = datetime.fromtimestamp(int(dt_c) / 1000, tz=timezone.utc)
                age_days = (datetime.now(tz=timezone.utc) - created).days
            except Exception:
                pass

        if age_days > 90:
            over_90 += inv_balance
            bucket = ">90"
        elif age_days > 60:
            over_60 += inv_balance
            bucket = "61-90"
        elif age_days > 30:
            over_30 += inv_balance
            bucket = "31-60"
        else:
            current += inv_balance
            bucket = "Current"

        inv_rows += f"""<tr>
            <td>{_safe(inv_ida)}</td>
            <td>{inv_date}</td>
            <td>{_safe(select_lists.label('receipt', 'terms', inv_terms))}</td>
            <td class="text-right">{_money(inv_total)}</td>
            <td class="text-right">{_money(inv_balance)}</td>
            <td class="text-center">{bucket}</td>
        </tr>"""

    pmt_rows = ""
    for pmt in cash_entries:
        pmt_ida = getattr(pmt, "ida", "") if hasattr(pmt, "ida") else pmt.get("ida", "")
        pmt_date = _date_str(getattr(pmt, "dt_created", None) if hasattr(pmt, "dt_created") else pmt.get("dt_created"))
        pmt_total = Decimal(str(pmt.get("total", 0) if isinstance(pmt, dict) else pmt.signed_amount))   # a sample, or Cash
        pmt_rows += f"""<tr>
            <td>{_safe(pmt_ida)}</td>
            <td>{pmt_date}</td>
            <td class="text-right">{_money(pmt_total)}</td>
        </tr>"""

    cash_entries_section = ""
    if pmt_rows:
        cash_entries_section = f"""
        <div class="doc-title" style="font-size:11pt; margin-top:14pt">Recent Payments</div>
        <table class="data-table">
            <thead><tr>
                <th>Payment #</th>
                <th>Date</th>
                <th class="text-right">Amount</th>
            </tr></thead>
            <tbody>{pmt_rows}</tbody>
        </table>
        """

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td style="width:50%">
            <div class="address-block">
                <strong>{_safe(contact_name)}</strong><br>
                {addr}
            </div>
        </td>
        <td>
            <table>
                <tr><td class="meta-label">As of:</td><td>{_safe(as_of)}</td></tr>
                <tr><td class="meta-label">Balance:</td><td><strong>{_money(total_balance)}</strong></td></tr>
            </table>
        </td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:12%">Invoice #</th>
            <th style="width:12%">Date</th>
            <th style="width:10%">Terms</th>
            <th class="text-right" style="width:14%">Total</th>
            <th class="text-right" style="width:14%">Balance</th>
            <th class="text-center" style="width:10%">Aging</th>
        </tr></thead>
        <tbody>{inv_rows}</tbody>
    </table>

    {cash_entries_section}

    <div class="clearfix">
        <div class="totals-section" style="width: 300pt">
            <table>
                <tr><td>Current:</td><td class="text-right">{_money(current)}</td></tr>
                <tr><td>31-60 Days:</td><td class="text-right">{_money(over_30)}</td></tr>
                <tr><td>61-90 Days:</td><td class="text-right">{_money(over_60)}</td></tr>
                <tr><td>Over 90 Days:</td><td class="text-right">{_money(over_90)}</td></tr>
                <tr class="total-row"><td>Total Due:</td><td class="text-right">{_money(total_balance)}</td></tr>
            </table>
        </div>
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template 8: Customs Proforma
# ---------------------------------------------------------------------------

def _template_customs_proforma(data: Dict, company: Dict) -> str:
    header = _render_header(company, "Proforma Invoice / Customs Declaration",
                            data.get("ida", ""), data.get("dt_created", ""))

    addr = _safe_lines(data.get("address_full"))

    rows = ""
    total_value = Decimal("0")
    total_weight = Decimal("0")

    for ln in data.get("lines", []):
        ext = Decimal(str(ln.get("amount", 0) or 0))
        total_value += ext
        w = ln.get("weight", 0) or 0
        try:
            total_weight += Decimal(str(w))
        except Exception:
            pass

        rows += f"""<tr>
            <td>{_safe(ln['item_number'])}</td>
            <td>{_safe(ln['item_name'])}</td>
            <td class="text-center">{_safe(ln['hs_code'])}</td>
            <td class="text-center">{_safe(ln['country_of_origin'])}</td>
            <td class="text-right">{_qty(ln['qty'])}</td>
            <td class="text-right">{_safe(ln['weight'])}</td>
            <td class="text-right">{_money(ln['unit_price'])}</td>
            <td class="text-right">{_money(ext)}</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}
        table.data-table th, table.data-table td {{ font-size: 8pt; padding: 3pt 4pt; }}
    </style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td style="width:50%">
            <div class="address-label">Consignee</div>
            <div class="address-block">
                <strong>{_safe(data.get('contact_name'))}</strong><br>
                {_safe(data.get('attention'))}<br>
                {addr}
            </div>
        </td>
        <td>
            <div class="address-label">Shipper</div>
            <div class="address-block">
                <strong>{_safe(company.get('name'))}</strong><br>
                {_safe(company.get('address'))}
            </div>
            <table>
                <tr><td class="meta-label">Terms:</td><td>{_safe(data.get('terms'))}</td></tr>
                <tr><td class="meta-label">Currency:</td><td>USD</td></tr>
            </table>
        </td>
    </tr></table>

    <table class="data-table">
        <thead><tr>
            <th style="width:10%">Item #</th>
            <th>Description</th>
            <th class="text-center" style="width:10%">HS Code</th>
            <th class="text-center" style="width:8%">Origin</th>
            <th class="text-right" style="width:7%">Qty</th>
            <th class="text-right" style="width:8%">Weight</th>
            <th class="text-right" style="width:10%">Unit Value</th>
            <th class="text-right" style="width:12%">Extended</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>

    <div class="clearfix">
        <div class="totals-section">
            <table>
                <tr><td>Total Weight:</td><td class="text-right">{total_weight}</td></tr>
                <tr class="total-row"><td>Total Value:</td><td class="text-right">{_money(total_value)}</td></tr>
            </table>
        </div>
    </div>

    <div class="footer">
        I declare that the information on this proforma invoice is true and correct
        to the best of my knowledge.<br><br>
        <strong>Signature:</strong> _________________ &nbsp;&nbsp;
        <strong>Date:</strong> _________________
    </div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Generic fallback template (table of model fields)
# ---------------------------------------------------------------------------

def _template_checklist_signoff(data: Dict, company: Dict) -> str:
    """What was signed, from the signoff's own copy (docs/services/checklists.py): later answers and
    a changed set do not reach it. The hash is worked out again here, so a changed copy says so."""
    from apps.docs.services.checklists import fingerprint
    row = data.get("record")
    signed = (getattr(row, "config", None) or {}).get("signoff")
    if not signed:
        raise ValueError("This record is not a signoff: print the row whose purpose is signoff")
    entries = signed.get("entries") or []
    rows = "".join(f"""<tr>
            <td>{_safe(e.get('question'))}</td>
            <td>{_safe(e.get('answer')) or '<em>open</em>'}</td>
            <td>{_safe((e.get('answered_by') or {}).get('email'))}</td>
            <td>{_date_str(e.get('dt_completed'))}</td>
        </tr>""" for e in entries)
    table = f"""<table class="data-table">
        <thead><tr><th>Question</th><th style="width:25%">Answer</th><th style="width:18%">Answered by</th>
            <th style="width:12%">Date</th></tr></thead>
        <tbody>{rows}</tbody>
    </table>""" if entries else ""
    same = fingerprint(entries) == signed.get("sha256")
    agent = f" (an agent login, {_safe((row.answered_by or {}).get('email'))})" if signed.get("by_agent") else ""
    signed_for = f"""<td><span class="meta-label">For:</span> {_safe(signed.get('for_name'))}</td>""" if signed.get("for_name") else ""
    note = f"""<p><span class="meta-label">Note:</span> {_safe_lines(signed.get('note'))}</p>""" if signed.get("note") else ""
    header = _render_header(company, row.question or "Signoff", data.get("ida", ""), _date_str(row.dt_completed))
    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <table class="meta-table"><tr>
        <td><span class="meta-label">Record:</span> {_safe(row.parent_model)} {_safe(row.parent_id)}</td>
        <td><span class="meta-label">Round:</span> {_safe(row.round)}</td>
        <td><span class="meta-label">Signed by:</span> {_safe(signed.get('by'))}{agent}</td>
        {signed_for}
    </tr></table>
    {note}
    {table}
    <div class="footer">
        {_safe(signed.get('answered'))} answered, {_safe(signed.get('open'))} open.
        {'This is what was signed' if same else '<strong>THIS IS NOT WHAT WAS SIGNED: the copy was changed</strong>'}
        (sha256 {_safe(signed.get('sha256'))}).
    </div>
    </body></html>"""


def _template_generic(data: Dict, company: Dict, report_name: str) -> str:
    header = _render_header(company, report_name, data.get("ida", ""),
                            data.get("dt_created", ""))

    # Single record with lines
    if data.get("lines"):
        meta_rows = ""
        for key in ["ida", "status", "dt_created", "contact_name", "terms",
                     "total", "balance"]:
            val = data.get(key)
            if val:
                meta_rows += f'<tr><td class="meta-label">{key.replace("_", " ").title()}:</td><td>{_safe(val)}</td></tr>'

        line_rows = ""
        for ln in data["lines"]:
            line_rows += f"""<tr>
                <td>{_safe(ln.get('line_number'))}</td>
                <td>{_safe(ln.get('item_number'))}</td>
                <td>{_safe(ln.get('item_name'))}</td>
                <td class="text-right">{_qty(ln.get('qty'))}</td>
                <td class="text-right">{_money(ln.get('unit_price'))}</td>
                <td class="text-right">{_money(ln.get('amount'))}</td>
            </tr>"""

        return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
        {header}
        <table class="meta-table">{meta_rows}</table>
        <table class="data-table">
            <thead><tr>
                <th>#</th><th>Item #</th><th>Description</th>
                <th class="text-right">Qty</th>
                <th class="text-right">Unit Price</th>
                <th class="text-right">Extended</th>
            </tr></thead>
            <tbody>{line_rows}</tbody>
        </table>
        </body></html>"""

    # List of records
    records = data.get("records", [])
    if records:
        sample = records[0] if records else None
        # Get field names from the first record
        if sample and hasattr(sample, '_meta'):
            field_names = _list_columns(type(sample))
        else:
            field_names = ["ida", "name", "status"]

        th_row = "".join(f"<th>{_safe(fn.replace('_', ' ').title())}</th>" for fn in field_names)
        listed = select_lists.labels(data["model"]) if data.get("model") else {}
        body_rows = ""
        for rec in records[:500]:
            cells = ""
            for fn in field_names:
                val = getattr(rec, fn, "") if hasattr(rec, fn) else rec.get(fn, "")
                if fn == "dt_created":
                    val = _date_str(val)
                elif isinstance(val, (dict, list)):
                    val = ""
                elif fn in listed:
                    val = select_lists.label(data["model"], fn, val)
                cells += f"<td>{_safe(val)}</td>"
            body_rows += f"<tr>{cells}</tr>"

        return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
        {header}
        <table class="data-table">
            <thead><tr>{th_row}</tr></thead>
            <tbody>{body_rows}</tbody>
        </table>
        <div class="footer">{len(records)} record(s)</div>
        </body></html>"""

    # Empty
    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}</style></head><body>
    {header}
    <p>No data available for this report.</p>
    </body></html>"""


# ---------------------------------------------------------------------------
# Template dispatcher
# ---------------------------------------------------------------------------

_TEMPLATE_MAP = {
    "invoice": _template_invoice,
    "invoice_standard": _template_invoice,
    "invoice_shipping": _template_invoice,
    "invoice_pp_ship": _template_invoice,
    "invoice_pp_standard": _template_invoice,
    "invoice_foreign": _template_invoice,
    "credit_memo": _template_invoice,
    "net_invoice": _template_invoice,
    "pick_list": _template_pick_list,
    "pick_request": _template_pick_list,
    "pick_pull_request": _template_pick_list,
    "packing_slip": _template_packing_slip,
    "packing_list": _template_packing_slip,
    "purchase_order": _template_purchase_order,
    "order_confirmation": _template_order_confirmation,
    "proforma_invoice": _template_customs_proforma,
    "customs_proforma": _template_customs_proforma,
    "commission_report": _template_commission_report,
    "broker_commission_report": _template_commission_report,
    "statement": _template_statement,
    "checklist_signoff": _template_checklist_signoff,
}


# What each layout prints of one record: the record's own paths, then its lines' (Q626: a role
# that may not view one of them is refused the report, with the field named). Paths are written as
# a role's view list writes them; {party} is the document's counterparty block (bill_to, vendor).
# The loaders also read keys the models do not declare (item.name, physical.hs_code): no list can
# name those, so _printed_paths leaves them out.
_HEAD = ("ida", "dt_created")
_PARTY = ("refs.links", "attention", "addresses.{party}.full_address")
_SELL_TOTALS = ("totals.amount", "totals.tax", "totals.shipping", "totals.total")
_ITEM = ("item.ida_item", "item.name", "item.description")
_SELL_LINES = _ITEM + ("quantity.active", "price.unit", "totals.amount")
_LAYOUT_PRINTS = {
    _template_invoice: (_HEAD + _PARTY + _SELL_TOTALS + ("totals.balance", "terms", "status", "phones.{party}.number",
                                                         "emails.{party}.email", "conditions_description"), _SELL_LINES),
    _template_pick_list: (_HEAD + ("refs.links",), _ITEM + ("item.bin", "quantity.remaining")),
    _template_packing_slip: (_HEAD + _PARTY + ("status",), _ITEM + ("quantity.active",)),
    _template_purchase_order: (_HEAD + _PARTY + ("terms", "conditions_description"),
                               _ITEM + ("quantity.active", "cost.unit", "totals.cost")),
    _template_order_confirmation: (_HEAD + _PARTY + _SELL_TOTALS + ("terms", "conditions_description"), _SELL_LINES),
    _template_customs_proforma: (_HEAD + _PARTY + ("terms",), _SELL_LINES + (
        "physical.hs_code", "physical.country_of_origin", "physical.weight")),
    _template_checklist_signoff: (("ida", "question", "answer", "answered_by", "dt_completed", "round", "parent_model",
                                   "parent_id", "config.signoff"), ()),
    _template_generic: (_HEAD + ("status", "refs.links", "terms", "totals.total", "totals.balance"),
                        ("line_number",) + _SELL_LINES),
}
#: A report with text of its own prints the record's number and date above it, and nothing else.
_OWN_TEXT_PRINTS = (_HEAD, ())
#: The Vendor Statement: the vendor, the bills we owe them and our last payments.
_STATEMENT_PRINTS = {"vendor": ("ida", "company", "address_id"),
                     "receipt": ("ida", "dt_created", "terms", "totals.total", "totals.balance"),
                     "cash": ("ida", "dt_created", "amount")}


def _printed_paths(model_name: str, record_paths, line_paths=()) -> List[str]:
    """The declared paths as leaves (or branches) of this model: a line's path is the record's
    lines.<path>, as a role's list on the document names it."""
    from apps.core.services import access
    from apps.core.services.field_leaves import model_leaves
    from common.schemas.aspects import counterparty_role
    key = access.model_key(model_name) or model_name
    party = counterparty_role(key) or ""
    leaves = model_leaves(key)["leaves"]
    asked = [p.format(party=party) for p in record_paths] + [f"lines.{p}" for p in line_paths]
    return [p for p in dict.fromkeys(asked) if p in leaves or any(leaf.startswith(f"{p}.") for leaf in leaves)]


def _refuse_unviewed(model_name: str, actor, record_paths, line_paths=()) -> None:
    """ReportRefused unless the caller's role views everything the layout prints of the record. The
    check is the list read's (_may_choose_by), so a report and a list refuse the same fields."""
    from apps.core.services.field_projection import criteria_paths
    from apps.core.views.wcapi import WCAPIGetView
    if actor is None:
        raise ValueError("A report is run by someone: pass the actor")
    model_cls = _get_model_class(model_name)
    if not model_cls:
        raise ValueError(f"Unknown model: {model_name}")
    criteria = criteria_paths(actor, model_name)
    hidden = [path for path in _printed_paths(model_name, record_paths, line_paths)
              if not WCAPIGetView._may_choose_by(model_name, model_cls, path, criteria)]
    if hidden:
        raise ReportRefused(model_name, hidden, "print")


def _resolve_template_key(report_name: str, report_data: Dict,
                          category: str) -> str:
    """Determine which built-in template to use."""
    # 1) Explicit template in report.data
    explicit = report_data.get("template", "") if isinstance(report_data, dict) else ""
    if explicit:
        key = re.sub(r'[^a-z0-9]+', '_', explicit.lower()).strip('_')
        if key in _TEMPLATE_MAP:
            return key

    # 2) Derive from report name
    key = re.sub(r'[^a-z0-9]+', '_', report_name.lower()).strip('_')
    if key in _TEMPLATE_MAP:
        return key

    # 3) Partial matches
    name_lower = report_name.lower()
    if "pick" in name_lower or "pull" in name_lower:
        return "pick_list"
    if "packing" in name_lower:
        return "packing_slip"
    if "purchase" in name_lower:
        return "purchase_order"
    if "proforma" in name_lower or "customs" in name_lower:
        return "customs_proforma"
    if "commission" in name_lower:
        return "commission_report"
    if "statement" in name_lower:
        return "statement"
    if "confirmation" in name_lower:
        return "order_confirmation"
    if "invoice" in name_lower or "credit memo" in name_lower:
        return "invoice"

    # 4) Category fallback
    if category == "statement":
        return "statement"

    return ""  # Will use generic


# ---------------------------------------------------------------------------
# Sample data normalization
# ---------------------------------------------------------------------------

def _normalize_sample_data(raw: Dict) -> Dict:
    """Convert sample JSON (nested item/quantity/price) to the flat format
    that built-in templates expect (item_number, item_name, qty, etc.).

    Sample JSON uses the same structure as config.form field references:
        item.ida_item, item.description, quantity.active, price.unit, etc.
    Templates expect the flat keys from _extract_line_fields():
        item_number, item_name, qty, unit_price, amount, etc.
    """
    data = dict(raw)
    if isinstance(data.get("company"), dict):      # the loader's flat record has the name
        data["company"] = data["company"].get("name", "")

    # Extract contact_name from refs if present
    refs = data.get("refs", {})
    if isinstance(refs, dict):
        links = refs.get("links", {})
        if isinstance(links, dict):
            contact = links.get("contact", {})
            if isinstance(contact, dict):
                data.setdefault("contact_name", contact.get("name", ""))

    # Flatten lines
    raw_lines = data.get("lines", [])
    flat_lines = []
    for ln in raw_lines:
        item = ln.get("item", {}) or {}
        qty = ln.get("quantity", {}) or {}
        price = ln.get("price", {}) or {}
        cost = ln.get("cost", {}) or {}
        line_totals = ln.get("totals", {}) or {}

        flat_lines.append({
            "line_number": ln.get("line_number", ""),
            "item_number": item.get("ida_item", "") or item.get("number", "") or item.get("ida", ""),
            "item_name": item.get("description", "") or item.get("name", ""),
            "uom": item.get("uom", ""),
            "bin_location": item.get("bin_location", "") or item.get("bin", ""),
            # A sample line stands alone: nothing has been taken from it, and it ships whole.
            **_line_quantities({"remaining": qty.get("active"), **qty}, shipped_is_active=True),
            "unit_price": price.get("unit", 0),
            "amount": line_totals.get("amount", 0),
            "discount_pct": price.get("discount_percent", 0) or price.get("discount_pct", 0),
            "unit_cost": cost.get("unit", 0),
            "extended_cost": line_totals.get("cost", 0),
            "tax_amount": line_totals.get("tax", 0),
            "weight": "",
            "country_of_origin": "",
            "hs_code": "",
            "comm_rate": 0,
            "comm_amount": 0,
        })

    data["lines"] = flat_lines
    return data


# ---------------------------------------------------------------------------
# Content report rendering (user-authored content via editor_type)
# ---------------------------------------------------------------------------

def _render_content_report(content: str, editor_type: str, company: Dict,
                            report_name: str, data: Dict) -> str:
    """Render user-authored report content according to editor_type."""
    header = _render_header(company, report_name,
                            data.get("ida", ""), data.get("dt_created", ""))

    if editor_type == 'markdown':
        try:
            import markdown
            body_html = markdown.markdown(content, extensions=['tables', 'fenced_code'])
        except ImportError:
            # Fallback: wrap in <pre> if markdown library not installed
            body_html = f'<pre>{_safe(content)}</pre>'
    elif editor_type == 'html':
        body_html = content          # the author's own markup, by the report's editor type
    else:
        # Plain text — preserve whitespace
        body_html = f'<pre style="white-space: pre-wrap; font-family: inherit;">{_safe(content)}</pre>'

    return f"""<!DOCTYPE html><html><head><style>{_BASE_CSS}
    .content-body {{ margin-top: 12pt; }}
    .content-body h1 {{ font-size: 14pt; margin: 12pt 0 6pt; }}
    .content-body h2 {{ font-size: 12pt; margin: 10pt 0 4pt; }}
    .content-body h3 {{ font-size: 11pt; margin: 8pt 0 4pt; }}
    .content-body table {{ border-collapse: collapse; width: 100%; margin: 8pt 0; }}
    .content-body th, .content-body td {{ border: 1px solid #ddd; padding: 4pt 6pt; font-size: 9pt; }}
    .content-body th {{ background: #f0f0f0; }}
    .content-body code {{ font-family: monospace; background: #f5f5f5; padding: 1pt 3pt; font-size: 9pt; }}
    .content-body pre {{ background: #f5f5f5; padding: 8pt; font-size: 9pt; overflow-x: auto; }}
    </style></head><body>
    {header}
    <div class="content-body">{body_html}</div>
    </body></html>"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def render_report(
    report_name: str,
    model_name: str,
    record_id: Optional[int] = None,
    filters: Optional[Dict] = None,
    fmt: str = "pdf",
    sample_data: Optional[Dict] = None,
    actor=None,
) -> Dict[str, Any]:
    """
    Render a report to PDF (or HTML).

    ``actor`` is who runs it, and every run of stored records needs one: the rows are the
    actor's, and a report that would choose rows by or print a field their role may not view is
    refused (ReportRefused), for one record as for a list (Q626).

    Parameters
    ----------
    sample_data : dict, optional
        If provided, use this data instead of loading from the database.
        Used by the report parade onboarding to render reports with
        polished sample data before the user has real records.

    Returns
    -------
    dict with keys:
        pdf_bytes : bytes (PDF content) or html : str (if fmt='html')
        filename  : str
        pages     : int (PDF only)
    """
    # 1) Look up report definition
    Report = django_apps.get_model("core", "Report")
    report_qs = Report.objects.filter(
        name=report_name,
        is_active=True,
        )
    if model_name:
        report_qs = report_qs.filter(
            Q(target_model=model_name) | Q(target_model="system") | Q(target_model="")
        )
    report_def = report_qs.first()

    if not report_def:
        raise ValueError(f"Report '{report_name}' not found for model '{model_name}'")

    effective_model = report_def.target_model or model_name
    report_data = report_def.config or {}
    category = report_def.category or "report"
    company = _get_company_info()

    # A report whose page its own code reads and draws, for the roles it names: the Balance Check
    # (balance_report.py). It is of no one record and takes no sample: the id and filters do not narrow it.
    from apps.core.services import balance_report
    if balance_report.is_this(report_def):
        html, found = balance_report.own_page(actor, company)
        return _as_asked(html, fmt, report_name, None,
                         {"report": report_def, "model": effective_model, "count": found, "ids": []})

    # 2) Load data — use sample_data if provided (parade onboarding)
    template_key = _resolve_template_key(report_name, report_data, category)

    if sample_data is not None:
        data = _normalize_sample_data(sample_data)
    elif template_key == "statement" and record_id:
        if effective_model != "vendor":
            raise ValueError("A customer's statement prints in the browser: use the customer's Statement report")
        data = _load_statement_data(record_id, actor)
    elif template_key == "commission_report":
        data = _load_commission_data(effective_model, record_id, filters, actor)
    elif record_id:
        if getattr(report_def, 'content', '') or '':
            prints = _OWN_TEXT_PRINTS
        else:
            prints = _LAYOUT_PRINTS[_TEMPLATE_MAP.get(template_key, _template_generic)]
        _refuse_unviewed(effective_model, actor, *prints)
        data = _load_single_record(effective_model, record_id)
    else:
        generic = not (getattr(report_def, 'content', '') or '') and template_key not in _TEMPLATE_MAP
        records = _load_list_data(effective_model, filters, actor, prints_columns=generic)
        data = {
            "records": records,
            "filters": filters or {},
        }

    # A select prints its label, as the form shows it; a list's rows are read by the model named here.
    data["model"] = effective_model
    for field in ("status", "terms"):
        if isinstance(data.get(field), str):
            data[field] = select_lists.label(effective_model, field, data[field])

    # What was printed, for the record of use (report_use.py): one record or a list.
    if record_id and sample_data is None:
        printed_ids, printed_count = [record_id], 1
    elif sample_data is None and isinstance(data.get("records"), list):
        printed_ids = [r.get("id") if isinstance(r, dict) else getattr(r, "pk", None) for r in data["records"]]
        printed_ids, printed_count = [i for i in printed_ids if i is not None], len(data["records"])
    else:
        printed_ids, printed_count = [], 0
    used = {"report": report_def, "model": effective_model, "count": printed_count, "ids": printed_ids}

    # 3) Render HTML
    #    If the report has user-authored content, render it according to editor_type
    editor_type = getattr(report_def, 'editor_type', 'plain') or 'plain'
    content_body = getattr(report_def, 'content', '') or ''

    if content_body:
        html = _render_content_report(content_body, editor_type, company,
                                       report_name, data)
    elif template_key and template_key in _TEMPLATE_MAP:
        html = _TEMPLATE_MAP[template_key](data, company)
    else:
        html = _template_generic(data, company, report_name)

    return _as_asked(html, fmt, report_name, record_id, used)


def _as_asked(html: str, fmt: str, report_name: str, record_id: Optional[int], used: Dict) -> Dict[str, Any]:
    """The drawn page as the caller asked for it: HTML, or its PDF."""
    if fmt == "html":
        return {"html": html, "filename": _make_filename(report_name, record_id, "html"), "pages": 0, "used": used}

    # 4) Convert to PDF
    doc = pdf_document(html)
    pdf_bytes = doc.write_pdf()
    page_count = len(doc.pages)

    filename = _make_filename(report_name, record_id, "pdf")

    return {
        "pdf_bytes": pdf_bytes,
        "filename": filename,
        "pages": page_count,
        "used": used,
    }


def _load_statement_data(record_id: int, actor) -> Dict[str, Any]:
    """A vendor, the bills we owe them (receipts) and the last payments, for the Vendor Statement:
    the rows the caller's role shows them, and only for a role that views what it prints of each
    (Q626). A customer's statement has one source, aged_receivables.customer_statement, and the
    browser draws it."""
    from apps.core.services.record_serialize import visible_queryset
    from common.json_lookups import totals_balance
    for model_name, paths in _STATEMENT_PRINTS.items():
        _refuse_unviewed(model_name, actor, paths)
    vendor = _get_model_class("vendor").objects.filter(id=record_id).first()
    if not vendor:
        raise ValueError(f"vendor id={record_id} not found")

    # Open documents: balance is a leaf of totals (.balance is a read-only property).
    owed = {"vendor_id": record_id, "is_active": True}
    return {
        "contact_name": getattr(vendor, "name", "") or vendor.ida or "",
        "address_full": vendor.address_full or "",
        "invoices": list(
            visible_queryset("receipt", actor=actor)[1].filter(**owed)
            .annotate(_balance=totals_balance())
            .exclude(_balance=0).exclude(_balance=None)
            .order_by("dt_created")[:500]),
        "cash_entries": list(visible_queryset("cash", actor=actor)[1].filter(**owed).order_by("-dt_created")[:20]),
        "as_of_date": datetime.now(tz=timezone.utc).strftime("%Y-%m-%d"),
    }


def _load_commission_data(model_name: str, record_id: Optional[int],
                          filters: Optional[Dict], actor) -> Dict[str, Any]:
    """Invoices with commission data: those the caller's role shows them, and only for a role
    that views what the report prints of them (Q626)."""
    from apps.core.services.field_projection import criteria_paths
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.views.wcapi import WCAPIGetView
    Invoice = _get_model_class("invoice")
    if not Invoice:
        raise ValueError("Invoice model not found")
    if actor is None:
        raise ValueError("A commission report is run by someone: pass the actor")
    criteria = criteria_paths(actor, "invoice")
    hidden = [path for path in ("ida", "dt_created", "totals.total", "finance")
              if not WCAPIGetView._may_choose_by("invoice", Invoice, path, criteria)]
    if hidden:
        raise ReportRefused("invoice", hidden, 'print')

    qs = visible_queryset("invoice", actor=actor)[1].filter(is_active=True)
    filters = filters or {}

    if record_id:
        # Single rep
        qs = qs.filter(
            Q(refs__links__rep__id=record_id) |
            Q(refs__links__rep__id=str(record_id))
        )

    if filters.get("dt_created__gte"):
        qs = qs.filter(dt_created__gte=filters["dt_created__gte"])
    if filters.get("dt_created__lte"):
        qs = qs.filter(dt_created__lte=filters["dt_created__lte"])

    records = list(qs.order_by("dt_created")[:2000])

    return {
        "records": records,
        "filters": {
            "rep_name": filters.get("rep_name", "All Reps"),
            "period_start": filters.get("period_start", ""),
            "period_end": filters.get("period_end", ""),
        },
    }


def _make_filename(report_name: str, record_id: Optional[int], ext: str) -> str:
    """Generate a clean filename."""
    slug = re.sub(r'[^a-zA-Z0-9]+', '_', report_name).strip('_').lower()
    ts = datetime.now(tz=timezone.utc).strftime("%Y%m%d")
    if record_id:
        return f"{slug}_{record_id}_{ts}.{ext}"
    return f"{slug}_{ts}.{ext}"


def get_available_reports(model_name: Optional[str] = None) -> List[Dict[str, Any]]:
    """List available reports, optionally filtered by model."""
    Report = django_apps.get_model("core", "Report")
    qs = Report.objects.filter(is_active=True)
    if model_name:
        qs = qs.filter(Q(target_model=model_name) | Q(target_model="system") | Q(target_model=""))
    qs = qs.order_by("target_model", "sort_order", "name")

    return [
        {
            "id": r.id,
            "name": r.name,
            "model_name": r.target_model or "",
            "category": r.category or "",
            "description": r.description or r.purpose or "",
            "output_type": r.output_type or "print",
        }
        for r in qs
    ]


def render_report_action(
    report_name: str,
    model_name: str,
    record_id: Optional[int] = None,
    filters: Optional[Dict] = None,
    fmt: str = "pdf",
    actor=None,
) -> Dict[str, Any]:
    """
    Manage-endpoint wrapper — returns metadata, not bytes.

    The actual PDF download goes through the report view endpoint.
    """
    result = render_report(report_name, model_name, record_id, filters, fmt, actor=actor)

    if fmt == "html":
        return {
            "filename": result["filename"],
            "pages": 0,
            "size_bytes": len(result.get("html", "")),
            "format": "html",
            "download_url": (
                f"/wcapi/report/?report={report_name}&model={model_name}"
                + (f"&id={record_id}" if record_id else "")
                + "&format=html"
            ),
        }

    pdf_bytes = result.get("pdf_bytes", b"")
    return {
        "filename": result["filename"],
        "pages": result["pages"],
        "size_bytes": len(pdf_bytes),
        "format": "pdf",
        "download_url": (
            f"/wcapi/report/?report={report_name}&model={model_name}"
            + (f"&id={record_id}" if record_id else "")
        ),
    }
