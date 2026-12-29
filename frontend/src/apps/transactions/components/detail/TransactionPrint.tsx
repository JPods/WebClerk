/* LastChecked: 2026-08-03 | WhereUsed: TransactionToolbar | WhoCreated: Claude */
import { getRecord } from '@/api/wcapi';
import type { DetailLayout } from '@/hooks/useDetailLayout';
import { formatDt } from '@/utils/fieldFormatters';
import { labelOfValue, selectOptionsOf } from '@/utils/fieldBehaviorsOf';
import { loadModelBehaviors } from '@/hooks/useModelBehaviors';
import { formatCurrency } from '@/utils/stringUtils';
import { NOT_AVAILABLE, given, sumGiven } from '@/utils/given';
import { SHIPPED_FORMATTING, number, type Formatting } from '@/utils/formatting';
import { getActiveLines } from '../../services/lineItemService';
import { commentsHtml, companyText, esc, logReportPrint, intoPrintWindow } from '@/components/print/UniversalPrint';

/**
 * Open a print-ready window rendering any transaction as clean HTML.
 * Reads column titles, field labels, and sell/exec family from the layout JSON.
 * Same data, same layout, purpose-built for output.
 *
 * Every value from a record, the company or the layout goes through esc(): the page is written
 * into a window of the app's own origin, so text printed as HTML ran as whoever printed it
 * (security audit H6, 2026-11-29).
 */
export async function openPrintWindow(
  data: any,
  companyInfo: any,
  _logos: any,
  documentText: any,
  modelName: string,
  layout?: DetailLayout | null,
  fmt: Formatting = SHIPPED_FORMATTING,
): Promise<void> {
  await intoPrintWindow('width=800,height=1000', async () => {
    // Resolve conditions text from Setting by id
    let conditionsText = '';
    if (data.conditions_description) {
      const parts = data.conditions_description.split('|');
      if (parts.length >= 2) {
        try {
          const res = await getRecord('setting', Number(parts[1]));
          const setting = res?.record || res;
          conditionsText = setting?.config?.current?.text || parts[0];
        } catch { conditionsText = parts[0]; }
      } else {
        conditionsText = parts[0];
      }
    }
    const html = renderPrintHtml(data, companyInfo, documentText, modelName, layout, conditionsText, fmt,
      await loadModelBehaviors(modelName));
    logReportPrint({ name: `${modelName} print` }, modelName, data);
    return html;
  });
}

/** The printed document as HTML: the data, the company, the layout's columns, and the stored
 *  formatting (the model's, overlaid by the customer's — a CAD customer prints CA$). */
export function renderPrintHtml(
  data: any,
  companyInfo: any,
  documentText: any,
  modelName: string,
  layout: DetailLayout | null | undefined,
  conditionsText: string,
  fmt: Formatting = SHIPPED_FORMATTING,
  behaviors: Record<string, any> = {},
): string {
  const d = data;
  const co = companyInfo;
  // Deleted lines are excluded from print: a printed document must not carry
  // a line that is about to be deleted. They remain visible on screen only.
  const lines = getActiveLines(d?.lines || []);
  const totals = d?.totals || {};

  // Determine sell vs exec from layout
  const lineCardSection = layout?.sections?.find((s: any) => s.type === 'line_card') as any;
  const isSellSide = (lineCardSection?.family || 'sell') === 'sell';

  // Read column definitions from layout
  const headerSection = layout?.sections?.find((s: any) => s.type === 'header') as any;
  const columns = headerSection?.columns || [
    { title: 'Customer', fields: [] },
    { title: 'Ship To', fields: [] },
    { title: modelName.charAt(0).toUpperCase() + modelName.slice(1), fields: [] },
  ];


  // Build header columns from layout
  const getFieldValue = (field: string): string => {
    if (field === 'company') return companyText(d?.company);
    if (field.includes('.')) {
      const val = field.split('.').reduce((obj: any, key: string) => obj?.[key], d);
      return val != null ? String(val) : '';
    }
    const val = d?.[field];
    if (val == null) return '';
    // A select prints its label, as the form shows it (Bill, 2026-12-20, Q437).
    const options = selectOptionsOf(behaviors[field]);
    if (options && typeof val !== 'object') return labelOfValue(options, val);
    if (typeof val === 'number' && (field.startsWith('dt_') || field.includes('date'))) {
      return formatDt(val, 'date', field, fmt);
    }
    // Strip pipe-delimited pointers (conditions)
    const s = String(val);
    return s.includes('|') ? s.split('|')[0] : s;
  };

  const renderColumn = (col: any): string => {
    const fields = (col.fields || []).map((f: any) => {
      const val = getFieldValue(f.field);
      if (!val && !f.label) return '';
      return `<div class="row"><span class="lbl">${esc(f.label || f.field)}</span><span>${esc(val)}</span></div>`;
    }).join('');
    return `<div><h3>${esc(col.title)}</h3>${fields}</div>`;
  };

  const headerHtml = columns.map(renderColumn).join('');

  // Build line rows — sell side shows price, exec side shows cost
  const priceLabel = isSellSide ? 'unit price' : 'unit cost';
  // What one is sold for after the line's discount, the server's figure: a column when any line has one, so
  // qty times it is the extended beside it.
  const discountedOf = (l: any) => given(l.totals?.discounted_unit);
  const anyDiscount = lines.some((l: any) => {
    const unit = given((isSellSide ? l.price : l.cost)?.unit), after = discountedOf(l);
    return unit !== undefined && after !== undefined && Math.abs(unit - after) > 0.000001;
  });
  const lineRows = lines.map((l: any) => {
    const item = l.item || {};
    const price = l.price || {};
    const cost = l.cost || {};
    const qty = l.quantity || {};
    const unitVal = given(isSellSide ? price.unit : cost.unit);
    const extVal = given(l.totals?.amount);
    return `<tr>
      <td>${esc(item.ida_item)}</td>
      <td style="text-align:right">${esc(qty.active)}</td>
      <td style="text-align:right;font-style:italic">${esc(qty.remaining)}</td>
      <td>${esc(item.description)}</td>
      <td style="text-align:right">${unitVal === undefined ? '' : esc(number(unitVal, fmt, 2))}</td>${anyDiscount ? `
      <td style="text-align:right">${discountedOf(l) === undefined ? '' : esc(number(discountedOf(l), fmt, 2))}</td>` : ''}
      <td style="text-align:right;font-style:italic">${extVal === undefined ? '' : esc(number(extVal, fmt))}</td>
    </tr>`;
  }).join('');

  // Qty total: no server-side aggregate — aggregate of per-line server values
  const totalQty = sumGiven(lines.map((l: any) => l.quantity?.active));
  // Extended total: the document's own, else the sum of its lines. An amount the server did not
  // send prints as nothing (the total: "Not available"), never as 0.00.
  const totalExt = given(totals.amount) ?? sumGiven(lines.map((l: any) => l.totals?.amount));
  const extra = (label: string, value: unknown) =>
    given(value) === undefined ? '' : `<span>${label}: ${esc(formatCurrency(given(value), fmt))}</span>`;
  const documentTotal = given(totals.total) === undefined ? NOT_AVAILABLE : formatCurrency(given(totals.total), fmt);

  const printName = `${modelName.toUpperCase()}_${d.ida}_${companyText(d.company).replace(/\s+/g, '_')}`;

  return `<!DOCTYPE html><html><head><title>${esc(printName)}</title>
    <style>body{font-family:-apple-system,system-ui,sans-serif;font-size:12px;color:#1a1a1a;margin:0.5in;line-height:1.4}
    table{width:100%;border-collapse:collapse}th,td{padding:4px 8px;border-bottom:1px solid #e2e8f0}
    th{text-align:left;font-size:11px;color:#64748b;border-bottom:2px solid #cbd5e1}
    .hdr{display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px;margin-bottom:16px}
    .hdr>div{border:1px solid #e2e8f0;border-radius:6px;padding:10px}
    .hdr h3{font-size:11px;font-weight:700;margin:0 0 6px;border-bottom:1px solid #f1f5f9;padding-bottom:4px}
    .row{display:flex;gap:8px;font-size:11px;padding:2px 0}.row .lbl{color:#94a3b8;width:60px;text-align:right;flex-shrink:0}
    .top{display:flex;justify-content:space-between;align-items:flex-start;border-bottom:2px solid #1e293b;padding-bottom:8px;margin-bottom:16px}
    .co{font-size:16px;font-weight:700}.co-addr{font-size:10px;color:#64748b}
    .doc-type{font-size:20px;font-weight:700;text-align:right}.doc-id{font-size:13px;font-family:monospace;color:#475569}
    .footer{margin-top:12px;padding-top:8px;border-top:2px solid #cbd5e1;display:flex;justify-content:flex-end;gap:16px;font-size:11px}
    .footer span{font-style:italic}.footer .total{font-weight:700;font-size:12px}
    .terms{margin-top:16px;padding-top:8px;border-top:1px solid #e2e8f0;font-size:10px;color:#64748b}
    @media print{@page{margin:0.5in;size:letter}}</style></head><body>
    <div class="top"><div><img src="/images/logo/webclerk.png" alt="" style="height:36px;margin-bottom:4px">
    <div class="co">${esc(co?.name || co?.legal_name || 'Company')}</div>
    <div class="co-addr">${esc(co?.address?.street1)}${co?.address?.street2 ? ', ' + esc(co.address.street2) : ''}</div>
    <div class="co-addr">${esc([co?.address?.city, co?.address?.state, co?.address?.zip].filter(Boolean).join(', '))}</div>
    <div class="co-addr">${esc([co?.phone, co?.email, co?.website].filter(Boolean).join(' · '))}</div></div>
    <div><div class="doc-type">${esc(modelName.toUpperCase())}</div><div class="doc-id">${esc(d.ida)}</div><div style="font-size:11px;color:#64748b">${esc(labelOfValue(selectOptionsOf(behaviors.status), d.status))}</div></div></div>
    <div class="hdr">${headerHtml}</div>
    <table><thead><tr><th>item</th><th style="text-align:right">qty</th><th style="text-align:right;font-style:italic">remain</th><th>description</th><th style="text-align:right">${esc(priceLabel)}</th>${anyDiscount ? '<th style="text-align:right">disc price</th>' : ''}<th style="text-align:right;font-style:italic">extended</th></tr></thead>
    <tbody>${lineRows}</tbody>
    <tfoot><tr style="border-top:2px solid #cbd5e1;font-weight:700"><td></td><td style="text-align:right">${esc(totalQty)}</td><td></td><td></td><td></td>${anyDiscount ? '<td></td>' : ''}<td style="text-align:right">${totalExt === undefined ? '' : esc(number(totalExt, fmt))}</td></tr></tfoot></table>
    <div class="footer">${extra('tax', totals.tax)}${extra('ship', totals.shipping)}${extra('other', totals.other)}${given(totals.finance_charge) ? extra('finance charge', totals.finance_charge) : ''}<span>|</span><span class="total">total: ${esc(documentTotal)}</span></div>
    ${commentsHtml(d.comments?.public) ? `<div class="terms"><strong>Notes:</strong> ${commentsHtml(d.comments.public)}</div>` : ''}
    ${d.conditions_description ? `<div class="terms"><strong>Conditions:</strong> <em>${esc(d.conditions_description)}</em><br>${esc(conditionsText)}</div>` : ''}
    ${d.terms || documentText?.invoice_comment ? `<div class="terms">${d.terms ? '<strong>Terms:</strong> ' + esc(d.terms) : ''}${documentText?.invoice_comment ? '<br>' + esc(documentText.invoice_comment) : ''}</div>` : ''}
    </body></html>`;
}
