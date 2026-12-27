/**
 * printLayoutTypes.ts — JSON schema for print_layout Setting records.
 *
 * Alice composes these section types to draft print layouts from user-uploaded
 * PDF/image examples. Users tweak field mappings in the DataBrowser.
 *
 * Stored in Setting.config with purpose='print_layout', parent_model='order'.
 */

// ---------------------------------------------------------------------------
// Field reference — dot-notation path into the record
// ---------------------------------------------------------------------------

export interface PrintField {
  field: string;        // dot-notation: "addresses.ship_to.company", "totals.amount"
  label?: string;       // display label; defaults to field name if omitted
  format?: 'text' | 'currency' | 'date' | 'number' | 'percent';
  align?: 'left' | 'right' | 'center';
  width?: string;       // CSS width: "40%", "120px"
  style?: string;       // "bold" | "italic" | "bold italic"
  flag?: string;        // a data_table column that stands out on a row whose list of this name has items
}

/** The party columns of a document's address blocks, naming the fields its record serves (the
 *  server's table: backend/common/schemas/aspects.DOCUMENT_PARTIES). Cash keeps its party's details
 *  in `company`; a model that is no document (customer, contact) has its own address_full. */
export function partyColumns(model: string): { title: string; fields: PrintField[] }[] {
  const block = (title: string, role: string) => ({ title, fields: [
    { field: `addresses.${role}.company`, label: 'Company' },
    { field: `addresses.${role}.attention`, label: 'Attn' },
    { field: `addresses.${role}.full_address`, label: 'Address' }] });
  const own = (title: string, attention: string, address: string) => ({ title, fields: [
    { field: attention, label: 'Attn' }, { field: 'company', label: 'Company' }, { field: address, label: 'Address' }] });
  switch (model) {
    case 'quote': case 'order': case 'invoice': case 'workorder':
      return [own('Bill To', 'attention', 'addresses.bill_to.full_address'), block('Ship To', 'ship_to')];
    case 'purchase':
      return [own('Vendor', 'attention', 'addresses.vendor.full_address'), block('Ship To', 'ship_to')];
    case 'receipt':
      return [own('Vendor', 'attention', 'addresses.vendor.full_address')];
    case 'cash':
      return [own('Received From', 'company.attention', 'company.full_address')];
    default:
      return [own('Contact', 'attention', 'address_full')];
  }
}

// ---------------------------------------------------------------------------
// Section types — closed set that Alice knows how to compose
// ---------------------------------------------------------------------------

export interface CompanyHeaderSection {
  type: 'company_header';
  logo?: boolean;
  show_address?: boolean;
  show_contact?: boolean;
}

export interface AddressBlocksSection {
  type: 'address_blocks';
  columns: {
    title: string;
    fields: PrintField[];
  }[];
}

export interface MetaRowSection {
  type: 'meta_row';
  fields: PrintField[];
}

export interface CommentsSection {
  type: 'comments';
  source: string;       // dot-notation field: "comments.public"
  label?: string;
}

export interface LineItemsSection {
  type: 'line_items';
  columns: PrintField[];
  show_footer_totals?: boolean;
  /** SVG row height in points — used to clone and offset line panel <g> groups */
  row_height?: number;
  /** SVG group ID for the line panel template row (cloned per line item) */
  svg_panel_id?: string;
}

export interface TotalsSection {
  type: 'totals';
  rows: (PrintField & { bold?: boolean })[];
  left_text?: string;   // "Thank you for your order."
}

export interface ConditionsSection {
  type: 'conditions';
  source: string;       // "conditions_description"
}

export interface SignatureSection {
  type: 'signature';
  preamble?: string;
  blocks: {
    label: string;
    lines?: string[];   // ["Signature", "Date"]; a block without them is one line to sign, its label
  }[];
}

/** Body detail — non-repeating fields (attention, company, address, phone) */
export interface DetailFieldsSection {
  type: 'detail_fields';
  fields: PrintField[];
}

export interface FooterSection {
  type: 'footer';
  fields: PrintField[];
}

/** An invoice's packages: the list of them, then a slip for each on a page of its own (Q727); or the slip of one package */
export interface PackagesSection {
  type: 'packages';
  /** Leave a blank space on each slip for the carrier's label. WebClerk does not buy or print it yet. */
  label_area?: boolean;
}

/** The record's ida as a bar code: a package's tag */
export interface BarcodeSection {
  type: 'barcode';
}

/** List report — renders passed-in rows (from db.list) as a grouped table */
export interface DataTableSection {
  type: 'data_table';
  /** Column definitions — same PrintField format as line_items */
  columns: PrintField[];
  /** Field to group rows by (e.g. 'customer_id', 'status') — optional */
  group_by?: string;
  /** Label for group headers (e.g. 'Customer', 'Status') */
  group_label?: string;
  /** Show subtotals per group for currency/number columns */
  group_subtotals?: boolean;
  /** Show grand totals at bottom */
  grand_totals?: boolean;
  /** Under a row, one line for each item of the list it carries at `source` (a customer's payments) */
  detail?: { source: string; label?: string; fields: PrintField[] };
}

/** Conditional text — first matching rule wins (top-down).
 *  Rules reference config paths; renderer resolves against record data.
 *  Example: statement dunning messages based on aging buckets. */
export interface ConditionalTextSection {
  type: 'conditional_text';
  /** Dot-path into report config where rules are stored (e.g. "statement.comments") */
  source: string;
}

export interface ConditionalTextRule {
  when?: string;      // expression: "statement.days_past_due > 60"
  default?: boolean;  // true = fallback if no other rule matches
  text: string;
  style?: string;     // "bold" | "italic"
}

export type PrintLayoutSection =
  | CompanyHeaderSection
  | AddressBlocksSection
  | MetaRowSection
  | DetailFieldsSection
  | CommentsSection
  | LineItemsSection
  | TotalsSection
  | ConditionsSection
  | SignatureSection
  | FooterSection
  | PackagesSection
  | BarcodeSection
  | DataTableSection
  | ConditionalTextSection;

// ---------------------------------------------------------------------------
// Top-level layout
// ---------------------------------------------------------------------------

export interface PrintLayout {
  model: string;
  family?: 'sell' | 'exec';
  paper?: 'letter' | 'legal' | 'a4';
  title?: string;        // "Order", "Invoice", "Purchase Order"
  version?: number;
  sections: PrintLayoutSection[];
  /** Repeat company header on every printed page */
  repeat_header?: boolean;
  /** Repeat footer on every printed page */
  repeat_footer?: boolean;
  /** Page break between groups (data_table group_by) */
  page_break_between_groups?: boolean;

  // --- Line panel pagination (runtime config — user can change these) ---
  /** Number of line item rows on page 1 (header takes space) */
  lines_page_1?: number;
  /** Number of line item rows on following pages */
  lines_following?: number;
  /** Max description lines before truncation with ellipsis (default 2).
   *  Each wrapped line consumes a slot from the line count budget.
   *  Set to 1 for strict truncate behavior. */
  max_description_lines?: number;

  // --- Standard footer/header offerings (user toggles these) ---
  /** Show "Page X of Y" in footer bottom-right */
  show_page_numbers?: boolean;
  /** Show domain name in footer bottom-center */
  show_domain?: boolean;

  // --- Text rendering ---
  /** Format for rich text fields (comments, conditions, terms).
   *  'markdown' = stored as markdown, rendered to HTML at print time.
   *  'plain' = no formatting (default).
   *  Rendered HTML injected into SVG via <foreignObject>. */
  text_format?: 'markdown' | 'plain';

  // --- SVG template ---
  /** SVG template string — designed externally, IDs map to field paths */
  svg_template?: string;
  /** SVG template for following pages (if different from page 1) */
  svg_template_following?: string;
}
