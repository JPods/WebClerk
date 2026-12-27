/**
 * UniversalPrint — JSON-driven print renderer.
 *
 * Reads a PrintLayout (from print_layout Setting) and record data,
 * renders HTML in a popup window, calls window.print().
 *
 * Alice drafts the PrintLayout JSON from user-uploaded PDF/image examples.
 * Users tweak field mappings in the DataBrowser Setting editor.
 */
import { formatDt } from '@/utils/fieldFormatters';
import apiClient from '@/api/axios';
import { getRecords, manageAction, recordPath } from '@/api/wcapi';
import { SHIPPED_FORMATTING, documentFormatting, money, number, type Formatting } from '@/utils/formatting';
import { labelOfValue, selectOptionsOf } from '@/utils/fieldBehaviorsOf';
import { loadModelBehaviors } from '@/hooks/useModelBehaviors';
import type {
  PrintLayout, PrintField,
  CompanyHeaderSection, AddressBlocksSection, MetaRowSection,
  DetailFieldsSection,
  CommentsSection, LineItemsSection, PackagesSection, BarcodeSection, TotalsSection,
  ConditionsSection, SignatureSection, FooterSection,
  DataTableSection, ConditionalTextSection, ConditionalTextRule,
} from './printLayoutTypes';

// ---------------------------------------------------------------------------
// Formatters
// ---------------------------------------------------------------------------

/** The formatting of the document being rendered (generatePrintHtml sets it for its pass):
 *  the model's definition overlaid by the customer's or vendor's (utils/formatting). */
let current: Formatting = SHIPPED_FORMATTING;
/** The printed model's field behaviors, set the same way: a select prints its label, as the form
 *  shows it (Bill, 2026-12-20, Q437). A line and a nested row are other models: theirs print as stored. */
let behaviors: Record<string, any> = {};

function fmtCurrency(v: unknown): string {
  if (v == null || v === '') return '';
  const n = typeof v === 'number' ? v : Number(v);
  if (isNaN(n)) return String(v);
  return money(n, current);
}

function fmtDate(v: unknown): string {
  if (!v) return '';
  return formatDt(v, 'date', undefined, current);
}

function fmtNumber(v: unknown): string {
  if (v == null || v === '') return '';
  const n = typeof v === 'number' ? v : Number(v);
  if (isNaN(n)) return String(v);
  return number(n, current);
}

function fmtPercent(v: unknown): string {
  if (v == null || v === '') return '';
  const n = typeof v === 'number' ? v : Number(v);
  if (isNaN(n)) return String(v);
  return (n * 100).toFixed(1) + '%';
}

export function formatValue(v: unknown, format?: string, fmt?: Formatting): string {
  if (fmt) current = fmt;
  if (format === 'currency') return fmtCurrency(v);
  if (format === 'date') return fmtDate(v);
  if (format === 'number') return fmtNumber(v);
  if (format === 'percent') return fmtPercent(v);
  if (v == null || v === '') return '';
  const s = String(v);
  // Strip pipe-delimited pointers (conditions_description: "Standard|505|1")
  return s.includes('|') ? s.split('|')[0] : s;
}

// ---------------------------------------------------------------------------
// Dot-notation field resolver
// ---------------------------------------------------------------------------

/** A record's company as printed text. A document's company is an envelope {id, ida, name, …} and
 *  prints its name; a customer's, vendor's or contact's company is a text column. An envelope with
 *  no name prints empty: no other field stands in for it. */
export function companyText(company: unknown): string {
  const name = company && typeof company === 'object' ? (company as { name?: unknown }).name : company;
  return name == null ? '' : String(name);
}

function resolve(data: any, path: string): unknown {
  if (!data || !path) return undefined;
  if (path === 'company') return companyText(data.company);
  return path.split('.').reduce((obj: any, key: string) => obj?.[key], data);
}

/** A measure is an envelope {value, unit} (a line's physical.weight): it prints as its value and unit. */
function isMeasure(v: unknown): v is { value: unknown; unit?: string } {
  return !!v && typeof v === 'object' && 'value' in v && 'unit' in v;
}

function resolveField(data: any, field: PrintField, lists: Record<string, any> = behaviors): string {
  const raw = resolve(data, field.field);
  const options = selectOptionsOf(lists[field.field]);
  if (options && typeof raw !== 'object') return labelOfValue(options, raw);
  if (isMeasure(raw)) return [formatValue(raw.value, field.format), raw.unit].filter(Boolean).join(' ');
  return formatValue(raw, field.format);
}

// ---------------------------------------------------------------------------
// HTML helpers
// ---------------------------------------------------------------------------

/** Record text as HTML text: every value a print page interpolates goes through this (one
 *  escaper for both print renderers; security audit H6, 2026-11-29). null/undefined print empty. */
export function esc(s: unknown): string {
  if (s == null) return '';
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function styleAttr(field: PrintField): string {
  const parts: string[] = [];
  if (field.align === 'right') parts.push('text-align:right');
  if (field.align === 'center') parts.push('text-align:center');
  if (field.width) parts.push(`width:${field.width}`);
  if (field.style?.includes('bold')) parts.push('font-weight:700');
  if (field.style?.includes('italic')) parts.push('font-style:italic');
  return parts.length ? ` style="${parts.join(';')}"` : '';
}

/** A flagged column stands out where a row carries something to act on, even when its sum is zero. */
const flagAttr = (field: PrintField, rows: any[]): string =>
  field.flag && rows.some((row) => (resolve(row, field.flag!) as any[] | undefined)?.length) ? ' class="up-flag"' : '';

// ---------------------------------------------------------------------------
// Section renderers
// ---------------------------------------------------------------------------

function renderCompanyHeader(section: CompanyHeaderSection, _data: any, company: any): string {
  const name = company?.name || company?.legal_name || 'Company';
  const addr = company?.address || {};
  const street = [addr.street1, addr.street2].filter(Boolean).join(', ');
  const cityLine = [addr.city, addr.state, addr.zip].filter(Boolean).join(', ');
  const contact = [company?.phone, company?.email, company?.website].filter(Boolean).join(' · ');

  return `<div class="up-company-header">
    ${section.logo !== false ? '<img src="/images/logo/webclerk.png" alt="" class="up-logo">' : ''}
    <div>
      <div class="up-company-name">${esc(name)}</div>
      ${section.show_address !== false ? `<div class="up-company-sub">${esc(street)}</div><div class="up-company-sub">${esc(cityLine)}</div>` : ''}
      ${section.show_contact !== false && contact ? `<div class="up-company-sub">${esc(contact)}</div>` : ''}
    </div>
  </div>`;
}

function renderAddressBlocks(section: AddressBlocksSection, data: any): string {
  const cols = section.columns.map(col => {
    const rows = col.fields.map(f => {
      const val = resolveField(data, f);
      if (!val && !f.label) return '';
      return `<div class="up-addr-row"><span class="up-addr-label">${esc(f.label || f.field)}</span><span>${esc(val)}</span></div>`;
    }).filter(Boolean).join('');
    return `<div class="up-addr-col"><div class="up-addr-title">${esc(col.title)}</div>${rows}</div>`;
  }).join('');
  return `<div class="up-addr-blocks">${cols}</div>`;
}

function renderMetaRow(section: MetaRowSection, data: any): string {
  const items = section.fields.map(f => {
    const val = resolveField(data, f);
    return `<div class="up-meta-item"><span class="up-meta-label">${esc(f.label || f.field)}</span><span>${esc(val || '--')}</span></div>`;
  }).join('');
  return `<div class="up-meta-row">${items}</div>`;
}

function renderDetailFields(section: DetailFieldsSection, data: any): string {
  const items = section.fields.map(f => {
    const val = resolveField(data, f);
    return `<div class="up-detail-field"><span class="up-detail-label">${esc(f.label || f.field)}:</span> <span>${esc(val || '--')}</span></div>`;
  }).join('');
  return `<div class="up-detail-fields">${items}</div>`;
}

function renderComments(section: CommentsSection, data: any): string {
  // A channel is a list of entries {user, mgs, time} (comment_stamp.append_comment). Each one
  // prints as "time — user: mgs"; an entry object handed to esc() threw (Fable L5 M-4).
  const val = resolve(data, section.source);
  if (!val) return '';
  const entries: any[] = Array.isArray(val) ? val : [val];
  const lines = entries
    .map((e) => (e && typeof e === 'object'
      ? `${e.time ? `${e.time} — ` : ''}${e.user ? `${e.user}: ` : ''}${e.mgs ?? ''}`
      : String(e ?? '')))
    .filter((line) => line.trim());
  if (!lines.length) return '';
  return `<div class="up-comments"><strong>${esc(section.label || 'Comments')}:</strong> ${lines.map((l) => esc(l)).join('<br>')}</div>`;
}

function renderLineItems(section: LineItemsSection, data: any): string {
  const lines: any[] = data?.lines || [];
  const cols = section.columns;

  const thead = cols.map(c =>
    `<th${styleAttr(c)}>${esc(c.label || c.field)}</th>`
  ).join('');

  const tbody = lines.map((line: any) => {
    const cells = cols.map(c => {
      const val = resolveField(line, c, {});
      return `<td${styleAttr(c)}>${esc(val)}</td>`;
    }).join('');
    return `<tr>${cells}</tr>`;
  }).join('');

  let tfoot = '';
  if (section.show_footer_totals && lines.length > 0) {
    const footCells = cols.map((c) => {
      if (c.format === 'currency') {
        const total = lines.reduce((s: number, l: any) => {
          const v = resolve(l, c.field);
          return s + (typeof v === 'number' ? v : Number(v) || 0);
        }, 0);
        return `<td${styleAttr(c)} style="font-weight:700;border-top:2px solid #333;${c.align === 'right' ? 'text-align:right' : ''}">${fmtCurrency(total)}</td>`;
      }
      if (c.field.includes('quantity') || c.field.includes('qty')) {
        const total = lines.reduce((s: number, l: any) => {
          const v = resolve(l, c.field);
          return s + (typeof v === 'number' ? v : Number(v) || 0);
        }, 0);
        return `<td${styleAttr(c)} style="font-weight:700;border-top:2px solid #333;${c.align === 'right' ? 'text-align:right' : ''}">${total}</td>`;
      }
      return `<td style="border-top:2px solid #333"></td>`;
    }).join('');
    tfoot = `<tfoot><tr>${footCells}</tr></tfoot>`;
  }

  return `<table class="up-table"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody>${tfoot}</table>`;
}

/** The packages of an invoice, in a list, then one slip each; or the slip of one package. Where each went is
 *  its own (`ship_to`): an invoice readdressed since does not change it. `withPackages` reads them. */
function renderPackages(section: PackagesSection, data: any): string {
  const packages: any[] = data?.packages || [];
  if (!packages.length) return '<p>No packages on this invoice.</p>';
  const weight = (p: any) => (p.measure?.weight ? `${esc(p.measure.weight)} lb` : '');
  const items = (p: any): any[] => p.contents?.items || [];
  const goods = (p: any) => (!items(p).length ? '' : `<table class="up-table"><thead><tr><th>item</th><th>description</th><th class="up-num">quantity</th></tr></thead><tbody>${
    items(p).map((i) => `<tr><td>${esc(i.ida)}</td><td>${esc(i.description)}</td><td class="up-num">${esc(i.quantity)}</td></tr>`).join('')}</tbody></table>`);
  const lines = (...values: unknown[]) => values.map((v) => esc(v)).filter(Boolean).join('<br>');
  const slips = packages.map((p, n) => `<div class="up-box-slip${data.packages_listed ? ' up-group-break' : ''}">
    <div class="up-doc-title">${esc(p.kind)} ${esc(p.ida)}</div>
    ${data.packages_listed ? `<div class="up-doc-id">${esc(data.ida || data.id)} · ${n + 1} of ${packages.length}</div>` : ''}
    <div class="up-addr-blocks"><div class="up-addr-col"><div class="up-addr-title">ship to</div>${lines(p.ship_to?.company, p.ship_to?.attention, p.ship_to?.full_address)}</div>
    <div class="up-addr-col"><div class="up-addr-title">package</div>${[lines(p.carrier, p.service, p.tracking), weight(p)].filter(Boolean).join('<br>')}</div></div>
    ${goods(p)}
    ${section.label_area ? '<div class="up-label-area">shipping label</div>' : ''}
  </div>`).join('');
  if (!data.packages_listed) return slips;
  const list = packages.map((p) => `<tr><td>${esc(p.kind)} ${esc(p.ida)}</td><td>${items(p).map((i) =>
    `${esc(i.quantity)} ${esc(i.ida)}`).join(', ')}</td><td>${weight(p)}</td><td>${esc(p.tracking)}</td></tr>`).join('');
  return `<table class="up-table"><thead><tr><th>package</th><th>goods</th><th>weight</th><th>tracking</th></tr></thead><tbody>${list}</tbody></table>${slips}`;
}

/** The record's ida as a bar code. `bars` is the server's (package~barcode): a 1 is a dark module. */
function renderBarcode(_section: BarcodeSection, data: any): string {
  const bars = String(data?.bars || '');
  const quiet = 10;                                   // modules of white a scanner needs at each side
  const dark = [...bars.matchAll(/1+/g)].map((run) =>
    `<rect x="${quiet + run.index!}" y="0" width="${run[0].length}" height="40"/>`).join('');
  return `<div class="up-barcode"><svg viewBox="0 0 ${bars.length + 2 * quiet} 40" preserveAspectRatio="none" shape-rendering="crispEdges">${dark}</svg>
    <div class="up-doc-title">${esc(data?.ida)}</div></div>`;
}

function renderTotals(section: TotalsSection, data: any): string {
  const rows = section.rows.map(r => {
    const val = resolveField(data, r);
    const cls = r.bold || r.style?.includes('bold') ? ' class="up-total-final"' : '';
    return `<div${cls} class="up-total-row"><span>${esc(r.label || '')}</span><span>${esc(val)}</span></div>`;
  }).join('');

  return `<div class="up-totals-wrap">
    <div class="up-totals-left">${section.left_text ? `<p>${esc(section.left_text)}</p>` : ''}</div>
    <div class="up-totals-right">${rows}</div>
  </div>`;
}

function renderConditions(section: ConditionsSection, data: any): string {
  const raw = resolve(data, section.source);
  if (!raw) return '';
  const text = String(raw);
  const display = text.includes('|') ? text.split('|')[0] : text;
  return `<div class="up-conditions"><strong>Conditions:</strong> <em>${esc(display)}</em></div>`;
}

function renderSignature(section: SignatureSection): string {
  const preamble = section.preamble
    ? `<div class="up-sig-preamble">${esc(section.preamble)}</div>` : '';
  const blocks = section.blocks.map(b => {
    const lines = (b.lines ?? [b.label]).map(l => `<div class="up-sig-line">${esc(l)}</div>`).join('');
    return `<div class="up-sig-block">${lines}</div>`;
  }).join('');
  return `<div class="up-signature">${preamble}<div class="up-sig-row">${blocks}</div></div>`;
}

function renderFooter(section: FooterSection, data: any): string {
  const items = section.fields.map(f => {
    const val = resolveField(data, f);
    return `<div class="up-footer-box"><div class="up-footer-label">${esc(f.label || f.field)}</div><div>${esc(val || '--')}</div></div>`;
  }).join('');
  return `<div class="up-footer">${items}</div>`;
}

function renderDataTable(section: DataTableSection, data: any): string {
  const rows: any[] = data?.rows || [];
  if (!rows.length) return '<div class="up-comments">No records.</div>';

  const cols = section.columns;
  const groupBy = section.group_by;

  // Build grouped structure
  const groups: Map<string, any[]> = new Map();
  for (const row of rows) {
    const key = groupBy ? String(resolve(row, groupBy) ?? '(none)') : '__all__';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }

  const thead = cols.map(c =>
    `<th${styleAttr(c)}>${esc(c.label || c.field)}</th>`
  ).join('');

  // Render a totals row for currency/number columns
  function totalsRow(subset: any[], label: string, cls: string): string {
    const cells = cols.map((c, ci) => {
      if (c.format === 'currency' || c.format === 'number') {
        const total = subset.reduce((s: number, r: any) => {
          const v = resolve(r, c.field);
          return s + (typeof v === 'number' ? v : Number(v) || 0);
        }, 0);
        const formatted = c.format === 'currency' ? fmtCurrency(total) : fmtNumber(total);
        return `<td${flagAttr(c, subset)}${styleAttr(c)} style="font-weight:700;${c.align === 'right' ? 'text-align:right;' : ''}">${formatted}</td>`;
      }
      if (ci === 0) return `<td style="font-weight:700">${esc(label)}</td>`;
      return '<td></td>';
    }).join('');
    return `<tr class="${cls}">${cells}</tr>`;
  }

  const pageBreak = data?._layout?.page_break_between_groups;
  let tbody = '';
  let groupIndex = 0;
  for (const [groupKey, groupRows] of groups) {
    // Group header
    if (groupBy && groupKey !== '__all__') {
      const breakCls = pageBreak && groupIndex > 0 ? ' up-group-break' : '';
      tbody += `<tr class="up-group-header${breakCls}"><td colspan="${cols.length}" style="font-weight:700;background:#f0f0f0;padding:6px 8px;border-bottom:2px solid #333">${esc(section.group_label || groupBy)}: ${esc(groupKey)} (${groupRows.length})</td></tr>`;
      groupIndex++;
    }
    // Data rows
    for (const row of groupRows) {
      const cells = cols.map(c => {
        const val = resolveField(row, c);
        return `<td${flagAttr(c, [row])}${styleAttr(c)}>${esc(val)}</td>`;
      }).join('');
      tbody += `<tr>${cells}</tr>`;
      for (const item of (section.detail && resolve(row, section.detail.source) as any[]) || []) {
        const said = section.detail!.fields.map((f) =>
          `<span>${f.label ? `${esc(f.label)} ` : ''}${esc(resolveField(item, f, {}))}</span>`).join('');
        tbody += `<tr class="up-detail-row"><td colspan="${cols.length}"><span>${esc(section.detail!.label)}</span>${said}</td></tr>`;
      }
    }
    // Group subtotals
    if (section.group_subtotals && groupBy && groupKey !== '__all__') {
      tbody += totalsRow(groupRows, `Subtotal: ${groupKey}`, 'up-subtotal-row');
    }
  }

  // Grand totals
  let tfoot = '';
  if (section.grand_totals) {
    tfoot = `<tfoot>${totalsRow(rows, `Total (${rows.length} records)`, 'up-grand-total')}</tfoot>`;
  }

  return `<table class="up-table"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody>${tfoot}</table>`;
}

// Conditional text — evaluate rules against record data, first match wins
function evaluateCondition(expr: string, data: any): boolean {
  // Simple expression parser: "field.path > 0", "field.path == value"
  const match = expr.match(/^([a-zA-Z0-9_.]+)\s*(>|>=|<|<=|==|!=)\s*(.+)$/);
  if (!match) return false;
  const [, path, op, rawVal] = match;
  const left = Number(resolve(data, path) ?? 0);
  const right = Number(rawVal.trim());
  if (isNaN(left) || isNaN(right)) return false;
  switch (op) {
    case '>':  return left > right;
    case '>=': return left >= right;
    case '<':  return left < right;
    case '<=': return left <= right;
    case '==': return left === right;
    case '!=': return left !== right;
    default:   return false;
  }
}

function renderConditionalText(section: ConditionalTextSection, data: any): string {
  // Rules live in the report config at the source path (e.g. config.statement.comments)
  // The layout's _layout ref carries the full report config
  const reportConfig = (data as any)?._reportConfig || {};
  const rules: ConditionalTextRule[] = resolve(reportConfig, section.source) as any || [];
  if (!Array.isArray(rules) || rules.length === 0) return '';

  for (const rule of rules) {
    if (rule.default) {
      const s = rule.style === 'bold' ? 'font-weight:700;' : '';
      return `<div class="up-conditional-text" style="padding:8px 0;${s}">${esc(rule.text)}</div>`;
    }
    if (rule.when && evaluateCondition(rule.when, data)) {
      const s = rule.style === 'bold' ? 'font-weight:700;' : '';
      return `<div class="up-conditional-text" style="padding:8px 0;${s}">${esc(rule.text)}</div>`;
    }
  }
  return '';
}

// Renderer map
const RENDERERS: Record<string, (s: any, data: any, company: any) => string> = {
  company_header: renderCompanyHeader,
  address_blocks: renderAddressBlocks,
  meta_row: renderMetaRow,
  detail_fields: renderDetailFields,
  comments: renderComments,
  line_items: renderLineItems,
  packages: renderPackages,
  barcode: renderBarcode,
  totals: renderTotals,
  conditions: renderConditions,
  signature: renderSignature,
  footer: renderFooter,
  data_table: renderDataTable,
  conditional_text: renderConditionalText,
};

// ---------------------------------------------------------------------------
// CSS
// ---------------------------------------------------------------------------

const PRINT_CSS = `
body { font-family: -apple-system, system-ui, 'Segoe UI', sans-serif; font-size: 12px; color: #1a1a1a; margin: 0.5in; line-height: 1.4; }
.up-print-btn { padding: 8px 20px; font-size: 13px; font-weight: 600; background: #0d6efd; color: #fff; border: none; border-radius: 4px; cursor: pointer; margin-bottom: 16px; }
.up-company-header { display: flex; align-items: flex-start; gap: 12px; border-bottom: 2px solid #1e293b; padding-bottom: 8px; margin-bottom: 16px; }
.up-logo { height: 36px; }
.up-company-name { font-size: 16px; font-weight: 700; }
.up-company-sub { font-size: 10px; color: #64748b; }
.up-doc-info { margin-left: auto; text-align: right; }
.up-doc-title { font-size: 20px; font-weight: 700; }
.up-doc-id { font-size: 13px; font-family: monospace; color: #475569; }
.up-addr-blocks { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; margin-bottom: 12px; }
.up-addr-col { border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px; }
.up-addr-title { font-size: 11px; font-weight: 700; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.06em; margin-bottom: 6px; border-bottom: 1px solid #f1f5f9; padding-bottom: 4px; }
.up-addr-row { display: flex; gap: 8px; font-size: 11px; padding: 2px 0; }
.up-addr-label { color: #94a3b8; width: 70px; text-align: right; flex-shrink: 0; }
.up-meta-row { display: flex; gap: 8px; margin-bottom: 4px; flex-wrap: wrap; }
.up-meta-item { flex: 1; min-width: 120px; display: flex; gap: 4px; }
.up-meta-label { font-size: 10px; font-weight: 700; color: #94a3b8; white-space: nowrap; }
.up-detail-fields { margin: 8px 0; }
.up-detail-field { display: flex; gap: 6px; padding: 2px 0; font-size: 12px; }
.up-detail-label { font-weight: 700; color: #555; min-width: 100px; }
.up-comments { margin: 8px 0; padding: 8px 12px; background: #f8f9fa; border-radius: 4px; font-size: 11px; }
.up-table { width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 11px; }
.up-table th { border-bottom: 2px solid #333; padding: 6px 8px; font-size: 10px; font-weight: 700; color: #666; text-transform: uppercase; text-align: left; }
.up-table td { border-bottom: 1px solid #eee; padding: 5px 8px; vertical-align: top; }
.up-box-slip { margin-top: 24px; }
.up-label-area { width: 4in; height: 6in; margin-top: 16px; border: 1px dashed #999; color: #999; font-size: 10px; padding: 6px; page-break-inside: avoid; }
.up-table th.up-num, .up-table td.up-num { text-align: right; }
.up-barcode { width: 4in; margin-bottom: 16px; }
.up-barcode svg { display: block; width: 100%; height: 1in; }
.up-totals-wrap { display: flex; justify-content: space-between; margin-top: 16px; gap: 24px; }
.up-totals-left { flex: 1; font-size: 12px; color: #666; line-height: 1.6; }
.up-totals-right { width: 280px; border-left: 2px solid #bbb; padding-left: 16px; }
.up-total-row { display: flex; justify-content: space-between; padding: 3px 0; font-size: 12px; }
.up-total-final { display: flex; justify-content: space-between; padding: 6px 0 3px; font-size: 14px; font-weight: 700; border-top: 2px solid #333; margin-top: 4px; }
.up-conditions { margin-top: 16px; padding-top: 8px; border-top: 1px solid #e2e8f0; font-size: 10px; color: #64748b; }
.up-signature { margin-top: 24px; }
.up-sig-preamble { font-size: 10px; color: #666; margin-bottom: 8px; }
.up-sig-row { display: flex; gap: 24px; }
.up-sig-block { flex: 1; border: 1px solid #ccc; border-radius: 4px; padding: 12px 16px; }
.up-sig-line { border-bottom: 1px solid #333; margin-top: 28px; margin-bottom: 4px; font-size: 10px; color: #999; }
.up-footer { display: flex; gap: 16px; margin-top: 16px; border-top: 1px solid #ddd; padding-top: 12px; }
.up-footer-box { flex: 1; border: 1px solid #ddd; border-radius: 4px; padding: 8px 12px; text-align: center; }
.up-footer-label { font-size: 10px; font-weight: 700; color: #999; text-transform: uppercase; letter-spacing: 0.06em; margin-bottom: 4px; }
.up-flag { background: #fef3c7; font-weight: 700; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.up-detail-row td { padding: 2px 8px 4px 24px; color: #555; }
.up-detail-row span { margin-right: 14px; }
.up-group-header td { font-size: 11px; }
.up-subtotal-row td { border-top: 1px solid #999; font-size: 11px; }
.up-grand-total td { border-top: 2px solid #333; font-size: 12px; padding-top: 6px; }
.up-page-header { display: none; }
.up-page-footer { display: none; }
.up-group-break { page-break-before: auto; }
@media print {
  body { margin: 0; }
  .up-print-btn { display: none !important; }
  @page { margin: 10mm 8mm 20mm 8mm; size: letter; }
  table { page-break-inside: auto; }
  tr { page-break-inside: avoid; }
  thead { display: table-header-group; }
  tfoot { display: table-footer-group; }
  .up-page-header { display: block; position: running(pageHeader); }
  .up-page-footer { display: block; position: fixed; bottom: 0; left: 0; right: 0; font-size: 9px; color: #999; text-align: center; padding: 4px 0; border-top: 1px solid #ddd; }
  .up-group-break { page-break-before: always; }
}
`;

// ---------------------------------------------------------------------------
// HTML generation (pure function — used by both print popup and designer preview)
// ---------------------------------------------------------------------------

export { PRINT_CSS };

export function generatePrintHtml(
  data: any,
  companyInfo: any,
  layout: PrintLayout,
  reportConfig?: Record<string, unknown>,
  fmt: Formatting = SHIPPED_FORMATTING,
  modelBehaviors: Record<string, any> = {},
): string {
  current = fmt;
  behaviors = modelBehaviors;
  const title = layout.title || layout.model || 'Document';
  const isList = layout.sections.some(s => s.type === 'data_table') && !isOneRecordTable(layout);
  const ida = isList ? '' : (data?.ida || data?.id || '');
  const recordCount = isList ? (data?.rows?.length || 0) : 0;
  const printName = isList
    ? `${title.toUpperCase()}_${recordCount}_records`
    : `${title.toUpperCase()}_${ida}_${companyText(data?.company).replace(/\s+/g, '_')}`;

  const idLine = isList ? [`${recordCount} records`, data?.scope].filter(Boolean).join(' · ') : String(ida);
  const docInfo = `<div class="up-doc-info"><div class="up-doc-title">${esc(title.toUpperCase())}</div><div class="up-doc-id">${esc(idLine)}</div><div style="font-size:11px;color:#64748b">${esc(labelOfValue(selectOptionsOf(behaviors.status), data?.status))}</div></div>`;

  const renderData = { ...data, _layout: layout, _reportConfig: reportConfig || {} };

  const sectionsHtml = layout.sections.map(section => {
    const renderer = RENDERERS[section.type];
    if (!renderer) return `<!-- unknown section type: ${section.type} -->`;
    return renderer(section, renderData, companyInfo);
  }).join('\n');

  const bodyHtml = sectionsHtml.replace(
    '</div>\n  </div>',
    `</div>${docInfo}</div>`
  );

  const co = companyInfo || {};
  const footerParts = [co.name, co.domain, co.phone, co.email].filter(Boolean).join(' · ');
  const pageFooter = `<div class="up-page-footer">${esc(footerParts)}</div>`;

  return `<!DOCTYPE html><html><head><title>${esc(printName)}</title><style>${PRINT_CSS}</style></head><body>
    <button class="up-print-btn">Print ${esc(title)}</button>
    ${bodyHtml}
    ${pageFooter}
  </body></html>`;
}

// ---------------------------------------------------------------------------
// Main export — opens print popup
// ---------------------------------------------------------------------------

/** Tell the server a document was printed here (Bill, 2026-11-29: "log every report printed, when,
 *  by who"). The server never renders a browser print, so the browser says which report, model and
 *  records; the server takes who from the login. Never blocks the print. */
export function logReportPrint(report: { id?: number; name?: string } | undefined, model: string, data: any): void {
  const rows: any[] = Array.isArray(data?.rows) ? data.rows : [data];
  const ids = rows.map((r) => Number(r?.id)).filter((n) => Number.isFinite(n) && n > 0);
  manageAction('log_report_print', {
    ...(report?.id ? { report_id: report.id } : {}), report: report?.name || '', model,
    ids, count: rows.length,
  }).catch(() => { /* a print is never refused for its own record */ });
}

/** The record with quantity.packed on its lines, when an order's layout prints it: what was packed in
 *  the shipment, which no line stores (Bill, 2026-12-18, Q314). The server says it (order~packed), the
 *  figure its own packing slip prints. */
export async function withPacked(data: any, layout: PrintLayout): Promise<any> {
  const asks = layout.model === 'order' && layout.sections.some((s) =>
    s.type === 'line_items' && (s as LineItemsSection).columns.some((c) => c.field === 'quantity.packed'));
  if (!asks || !data?.id || !Array.isArray(data.lines)) return data;
  const res = await apiClient.post(`${recordPath('order', data.id)}packed/`, {});
  const packed: Record<string, number> = res.data.data.result.lines;
  return { ...data, lines: data.lines.map((l: any) => (
    { ...l, quantity: { ...l.quantity, packed: packed[String(l.id)] ?? 0 } })) };
}

/** The record with what its layout prints of packages: an invoice's own (a package names its invoice, the
 *  invoice stores none), a package as its own one slip, and a package's bar code. */
export async function withPackages(data: any, layout: PrintLayout): Promise<any> {
  const has = (type: string) => layout.sections.some((s) => s.type === type);
  if (!data?.id) return data;
  let shown = data;
  if (has('packages')) {
    shown = layout.model === 'package' ? { ...shown, packages: [data] }
      : { ...shown, packages_listed: true,
          packages: ((await getRecords('package', { invoice_id: data.id, limit: 500 })) as any).results
            .slice().sort((a: any, b: any) => a.id - b.id) };
  }
  if (has('barcode')) {
    const res = await apiClient.post(`${recordPath('package', data.id)}barcode/`, {});
    shown = { ...shown, bars: res.data.data.result.bars };
  }
  return shown;
}

/** A document for one record whose table lists others: a customer's Statement. A layout with a table and
 *  no address block is a list report, one row a record. */
export const isOneRecordTable = (layout: PrintLayout): boolean =>
  ['data_table', 'address_blocks'].every((type) => layout.sections.some((s) => s.type === type));

/** The customer with what they owe, when its layout is a Statement: the open invoices and unapplied
 *  payments as rows, and the figures as `statement`. The server ages them, for this and for the aged
 *  receivables report alike. */
export async function withStatement(data: any, layout: PrintLayout): Promise<any> {
  if (layout.model !== 'customer' || !isOneRecordTable(layout) || !data?.id) return data;
  const res = await apiClient.get(`/wcapi/reports/statement/${data.id}/`);
  const { statement } = res.data.data;
  return { ...data, rows: statement.lines, statement };
}

/** A list of customers whose form names their aging: the Aging Report. */
export const isAgingReport = (layout: PrintLayout): boolean =>
  layout.model === 'customer' && !isOneRecordTable(layout) && layout.sections.some((s) =>
    s.type === 'data_table' && (s as DataTableSection).columns.some((c) => c.field.startsWith('aging.')));

/** The Aging Report's rows: the aged receivables report's own customers, each with the payments it has
 *  not applied (Bill, 2026-12-20: "a flag to apply the payment or correct the payment data"). `whole`
 *  asks for everyone, with what names no customer, less the ids in `omit`; otherwise only the
 *  customers handed in. */
export async function withAging(data: any, layout: PrintLayout): Promise<any> {
  if (!isAgingReport(layout)) return data;
  const res = await apiClient.get('/wcapi/reports/aged_receivables/');
  const { customers, as_of_date } = res.data.data;
  const ids = new Set(data.whole ? data.omit : (data.rows ?? [data]).map((r: any) => Number(r?.id)));
  const rows = customers.filter((c: any) => (data.whole ? !ids.has(c.id) : ids.has(c.id)))
    .map((c: any) => {
      const payments = c.lines.filter((l: any) => l.credits !== 0);
      return { ...c, payments, to_correct: c.id === null ? c.lines : payments };   // its invoices want a customer
    });
  return { rows, as_of_date, scope: data.scope };
}

/** The page's Print button prints, and a logo that did not load is hidden. Wired from here because a
 *  print window inherits this site's Content-Security-Policy, which stops a handler in the page. */
export function wirePrintPage(w: Window): void {
  w.document.querySelector('.up-print-btn')?.addEventListener('click', () => w.print());
  w.document.querySelectorAll<HTMLImageElement>('img.up-logo').forEach((logo) => {
    const hide = () => { logo.style.display = 'none'; };
    if (logo.complete && logo.src && !logo.naturalWidth) hide();
    else logo.addEventListener('error', hide);
  });
}

/** Opens a print window and writes what `build` makes into it. A build that fails is written there
 *  too, with its reason: a window left blank says nothing. A blocked window is thrown. */
export async function intoPrintWindow(features: string, build: () => Promise<string>, autoprint = true): Promise<void> {
  const w = window.open('', '_blank', features);
  if (!w) throw new Error('the browser blocked the print window');
  let html: string;
  try {
    html = await build();
  } catch (e: any) {
    const why = e?.response?.data?.message || e?.message || String(e);
    html = `<!DOCTYPE html><html><head><title>Did not print</title></head><body><h1>Did not print</h1><p role="alert">${esc(why)}</p></body></html>`;
    autoprint = false;
  }
  w.document.open();
  w.document.write(html);
  w.document.close();
  wirePrintPage(w);
  if (autoprint) setTimeout(() => w.print(), 300);
}

/** `asked` is the data, or a function that reads it: a window opened after a long read is blocked. */
export async function openUniversalPrint(
  asked: any,
  companyInfo: any,
  layout: PrintLayout,
  options?: { autoprint?: boolean; reportConfig?: Record<string, unknown>; formatting?: Formatting;
              report?: { id?: number; name?: string } },
): Promise<void> {
  await intoPrintWindow('width=850,height=1000', async () => {
    const data = typeof asked === 'function' ? await asked() : asked;
    // A slip with no quantities, or a statement with no invoices, would look like there were none.
    const shown = await withAging(await withStatement(await withPackages(await withPacked(data, layout), layout), layout), layout);
    // The form hands its formatting along; a dialog with only the record resolves it here.
    const fmt = options?.formatting ?? (layout.model && !Array.isArray(data?.rows)
      ? await documentFormatting(layout.model, shown) : SHIPPED_FORMATTING);
    const html = generatePrintHtml(shown, companyInfo, layout, options?.reportConfig, fmt,
      layout.model ? await loadModelBehaviors(layout.model) : {});
    logReportPrint(options?.report ?? { name: layout.title || `${layout.model} print` }, layout.model,
      isAgingReport(layout) ? shown : data);
    return html;
  }, options?.autoprint !== false);
}
