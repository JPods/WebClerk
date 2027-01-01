/* LastChecked: 2026-11-05 | WhereUsed: DbForm | WhoCreated: Claude */
import React, { useState } from 'react';
import { useAddOrg } from '@/hooks/useAddOrg';
import { communicationField } from '@/utils/communicationFields';
import { selectOptionsOf } from '@/utils/fieldBehaviorsOf';
import ActionSummaryFooter from '@/components/cards/ActionSummaryFooter';
import FieldRow, { labelColumnStyle } from './FieldRow';
import { getNestedValue } from './FieldRow';
import CardRenderer from '@/components/cards/CardRenderer';
import type { CardSpec } from '@/components/cards';
import { WIDGETS } from '@/components/widgets';
import ShipToSearch, { type ShipToSource } from './ShipToSearch';
import PartyContacts, { type PartyRole } from './PartyContacts';
import ItemImage from '@/components/common/ItemImage';
import { leafLabel } from '@/utils/leafLabel';
import { delinkLabel } from '@/utils/delinkLabel';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface CustSearchProps {
  /** customer or vendor — what the search finds and sets. */
  party: 'customer' | 'vendor';
  open: boolean;
  query: string;
  results: any[];
  searching: boolean;
  error: string;
  inputRef: React.RefObject<HTMLInputElement | null>;
  onToggle: (open: boolean) => void;
  onSearch: (query: string) => void;
  onSelect: (cust: any) => void;
}

export interface HeaderRendererProps {
  section: any;
  data: any;
  isEditing: boolean;
  modelName: string;
  onChange: (field: string, value: unknown) => void;
  custSearch?: CustSearchProps;
  /** Who a party block is taken from: the ship-to search (any contact or customer; Bill,
   *  2026-11-11) and the party's own contacts as contact, bill-to or ship-to (2026-12-10). */
  onPickPartyFrom?: (role: PartyRole, model: ShipToSource, id: number) => void;
  /** Named card specs from layout.card */
  cardSpecs?: Record<string, CardSpec>;
  /** Field behaviors from Setting config.behaviors — drives label styles and select options */
  behaviors?: Record<string, any>;
  /** A field kept in another record (a contact's phone, address, domain, email; an org's from
   *  its primary contact) opens that record's card instead of an input (Bill, 2026-11-03). */
  onOpenField?: (field: string, el: HTMLElement) => void;
  /** Which fields open a card; the model's communication fields when not given. */
  opensField?: (field: string) => boolean;
  /** A contact whose org search finds nothing makes the org (Bill, 2026-10-16). */
  onCreateOrg?: (field: string, typed: string) => void | Promise<void>;
  /** System stamps this login may unlock on this record (utils/documentDate). */
  unlockFields?: string[];
  /** What the record's own state locks: the server's list (useRecordForm.locked). */
  lockedFields?: string[];
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/** Render header — supports card-based layout, three-column layout, and rows layout */
/** grid-template-columns for a header's cards: each card's weight, 1 when it has none. */
export function columnTemplate(columns: any[]): string {
  return (columns || []).map((c: any) => `minmax(0, ${Number(c?.weight) > 0 ? Number(c.weight) : 1}fr)`).join(' ');
}

/** The document's customer or vendor id, whether served as an id or an object. */
const partyId = (data: any, party: string): number | null => {
  const v = data?.[party];
  const id = typeof v === 'object' && v ? v.id : v;
  return Number(id) > 0 ? Number(id) : null;
};

const HeaderRenderer: React.FC<HeaderRendererProps> = ({ section, data, isEditing, modelName, onChange, custSearch, onPickPartyFrom, cardSpecs, behaviors = {}, onOpenField, opensField, onCreateOrg, unlockFields = [], lockedFields }) => {
  const addOrg = useAddOrg();
  const [addRefused, setAddRefused] = useState('');
  const opens = opensField ?? ((field: string) => !!communicationField(modelName, field));

  // ── Card-based layout (new: header.cards references named card specs) ──
  if (section.header?.cards && cardSpecs) {
    const cardNames: string[] = section.header.cards;
    const resolvedCards = cardNames
      .map((name: string) => cardSpecs[name])
      .filter(Boolean);

    if (resolvedCards.length > 0) {
      return (
        <div className={`grid grid-cols-${resolvedCards.length} gap-3`}>
          {resolvedCards.map((spec, idx) => (
            <CardRenderer
              key={spec.title || idx}
              spec={spec}
              data={data}
              isEditing={isEditing}
              onChange={onChange}
              behaviors={behaviors}
            />
          ))}
        </div>
      );
    }
  }

  // ── Three-column layout (legacy: section.columns inline) ──
  if (section.layout === 'three-column' && section.columns) {
    const colCount = section.columns.length;
    const labelOf = (f: any): string =>
      (f.label === f.field && communicationField(modelName, f.field)?.label) || f.label
      || (behaviors[f.field] || {}).label || f.field;
    // A card is as wide as its weight says (design mode: drag a card's edge); cards with no
    // weight share the row equally. The number of fields in a card says how tall it is, not
    // how wide (Bill, 2026-11-14).
    const templateCols = columnTemplate(section.columns);
    return (
      <div className="grid gap-3" style={{ gridTemplateColumns: colCount <= 1 ? '1fr' : templateCols }}>
        {section.columns.map((col: any, colIdx: number) => {
          // Detect single-widget columns — render widget directly, no FieldRow
          const isSingleWidget = col.fields?.length === 1 && col.fields[0].type && WIDGETS[col.fields[0].type];
          const widgetField = isSingleWidget ? col.fields[0] : null;
          const widgetType = widgetField?.type;
          const Widget = widgetType ? WIDGETS[widgetType] : null;
          const widgetVal = widgetField ? getNestedValue(data, widgetField.field) : undefined;

          return (
          <div
            key={colIdx}
            className="rounded-lg p-3"
            style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border, #dee2e6)',
                     ...labelColumnStyle((col.fields || []).map(labelOf)) }}
            data-component="HeaderRenderer"
            data-model={modelName}
            data-column={col.title}
            data-source={`setting.config.layout.form.default.sections[${0}].columns[${colIdx}]`}
          >
            <div className="font-bold mb-2 pb-1 flex items-center gap-2 db-font-sm"
              style={{ color: 'var(--db-text, #212529)', borderBottom: '1px solid var(--db-border-light, #e9ecef)' }}>
              <span>{col.title}</span>
              {col.title_ida && custSearch && data?.[custSearch.party] && (
                <span className="font-mono font-normal db-font-xs" style={{ color: 'var(--db-text-dim)' }}>
                  {custSearch.party === 'vendor' ? 'vendor ' : ''}#{typeof data[custSearch.party] === 'object' ? data[custSearch.party].id : data[custSearch.party]}
                </span>
              )}
              {(col.title === 'bill_to' || col.title === 'ship_to') && isEditing && onPickPartyFrom && custSearch && partyId(data, custSearch.party) && (
                <PartyContacts party={custSearch.party} orgId={partyId(data, custSearch.party)!} data={data}
                  roles={['contact', 'bill_to', 'ship_to']} onPick={onPickPartyFrom} />
              )}
              {col.title === 'ship_to' && isEditing && onPickPartyFrom && <ShipToSearch onPick={(model, id) => onPickPartyFrom('ship_to', model, id)} />}
              {col.title_ida && isEditing && custSearch && !custSearch.open && (
                <button
                  type="button"
                  className="ml-auto db-font-xs text-slate-400 hover:text-blue-600 px-1 py-0.5 rounded hover:bg-blue-50"
                  title={`Search ${custSearch.party}s`}
                  onClick={() => custSearch.onToggle(true)}
                >🔍</button>
              )}
              {col.title_ida && isEditing && custSearch?.open && (
                <div className="ml-auto relative">
                  <input
                    ref={custSearch.inputRef}
                    type="text"
                    value={custSearch.query}
                    onChange={(e) => custSearch.onSearch(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Escape') { custSearch.onToggle(false); custSearch.onSearch(''); } }}
                    placeholder="bil,jame or 612..."
                    className="db-font-sm px-2 py-0.5 w-44 rounded focus:outline-none focus:ring-1 focus:ring-blue-500"
                    style={{ border: '1px solid var(--db-accent)', background: 'var(--db-input-bg, #fff)', color: 'var(--db-text, #212529)' }}
                  />
                  {custSearch.searching && <span className="absolute right-2 top-0.5 db-font-xs text-slate-400">...</span>}
                  {custSearch.results.length > 0 && (
                    <div className="absolute top-6 left-0 w-96 rounded shadow-lg z-50 max-h-60 overflow-y-auto"
                      style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border, #dee2e6)' }}>
                      {custSearch.results.map((c: any) => (
                        <button
                          key={c.id}
                          type="button"
                          className="w-full text-left px-3 py-2 db-font-sm last:border-0"
                          style={{ borderBottom: '1px solid var(--db-border-light, #e9ecef)' }}
                          onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--db-row-hover)')}
                          onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
                          onClick={() => custSearch.onSelect(c)}
                        >
                          <div className="flex items-baseline gap-2">
                            <span className="font-medium" style={{ color: 'var(--db-text)' }}>{c.company || c.display_name || `#${c.id}`}</span>
                            <span className="font-mono db-font-xs" style={{ color: 'var(--db-text-dim)' }}>#{c.id}</span>
                          </div>
                          <div className="db-font-xs mt-0.5" style={{ color: 'var(--db-text-muted)' }}>
                            {[c.attention, c.phone, c.address_full || c.email].filter(Boolean).join(' · ')}
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                  {custSearch.query.length >= 2 && !custSearch.searching && custSearch.results.length === 0 && (
                    <div className="absolute top-6 left-0 w-72 rounded shadow-lg z-50 px-3 py-2 db-font-sm"
                      style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border, #dee2e6)', color: 'var(--db-text-muted)' }}>
                      {custSearch.error
                        ? <div data-wc="party-search-failed">The search failed: {custSearch.error}</div>
                        : <div>No {custSearch.party}s found</div>}
                      {!custSearch.error && <button type="button" className="db-section-header__action mt-1" data-wc="add-party"
                        onClick={async () => {
                          try { custSearch.onSelect(await addOrg(custSearch.party, custSearch.query)); setAddRefused(''); }
                          catch (err: any) { setAddRefused(err?.response?.data?.message || err?.message || String(err)); }
                        }}>+ add {custSearch.party} "{custSearch.query}"</button>}
                      {addRefused && <div data-wc="add-party-refused">Could not add: {addRefused}</div>}
                    </div>
                  )}
                </div>
              )}
            </div>
            {/* An item's picture (layout column type item_image) */}
            {col.type === 'item_image' && data?.ida ? (
              <div className="flex justify-center items-center h-full">
                <ItemImage
                  ida={data.ida}
                  size="md"
                  alt={data.ida}
                  style={{ maxWidth: '100%', maxHeight: 240, objectFit: 'contain', borderRadius: 4 }}
                />
              </div>
            ) : isSingleWidget && Widget ? (
              <Widget
                name={widgetField!.field}
                value={widgetVal}
                onChange={(v: unknown) => onChange(widgetField!.field, v)}
                disabled={!isEditing}
                record={data}
              />
            ) : col.fields.map((f: any) => {
              // The behavior names the type when the field def doesn't; a select's options are the
              // definition's list and only that (Bill, 2026-11-05) — a layout carries none.
              const beh = behaviors[f.field] || {};
              const fieldType = f.type || beh.type;
              const options = selectOptionsOf(beh);
              return (
                <FieldRow
                  key={f.field}
                  field={f.field}
                  label={labelOf(f)}
                  data={data}
                  isEditing={isEditing}
                  options={options}
                  fieldType={fieldType}
                  lookup={beh.type === 'lookup' && beh.model ? { model: beh.model, valueField: beh.value, display: beh.display, pick: beh.pick } : undefined}
                  lockedFields={lockedFields}
                  lockedWhy={modelName === 'contact' ? `Use Workflow, "${delinkLabel(f.field)}", first` : undefined}
                  help={f.help}
                  onChange={onChange}
                  onOpen={onOpenField && opens(f.field) ? (el: HTMLElement) => onOpenField(f.field, el) : undefined}
                  onCreateOrg={onCreateOrg}
                  unlockable={unlockFields.includes(f.field)}
                />
              );
            })}
            {col.action_summary && (
              <ActionSummaryFooter spec={col} data={data} isEditing={isEditing} onChange={onChange} />
            )}
          </div>
          );
        })}
      </div>
    );
  }

  // ── Default rows layout ──
  return (
    <div className="rounded-lg p-3 space-y-2" style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border, #dee2e6)' }}>
      {(section.rows || []).map((row: any, rowIdx: number) => (
        <div
          key={rowIdx}
          className="grid gap-3"
          style={{ gridTemplateColumns: `repeat(${row.cols}, 1fr)` }}
        >
          {row.fields.map((field: string, fieldIdx: number) => {
            const val = field.includes('.') ? getNestedValue(data, field) : data?.[field];
            const label = row.label?.[fieldIdx] || leafLabel(field);
            const displayVal = val == null ? '—'
              : typeof val === 'object' ? (val as any)?.name || (val as any)?.display_name || JSON.stringify(val)
              : String(val);
            return (
              <div key={field} className="flex flex-col gap-0.5">
                <label className="db-font-xs font-medium" style={{ color: 'var(--db-text-muted)' }}>{label}</label>
                {isEditing ? (
                  <input
                    type="text"
                    value={displayVal === '—' ? '' : displayVal}
                    onChange={(e) => onChange(field, e.target.value)}
                    className="db-font-sm px-2 py-1 rounded"
                    style={{ border: '1px solid var(--db-input-border, #ced4da)', background: 'var(--db-input-bg, #fff)', color: 'var(--db-text, #212529)' }}
                  />
                ) : (
                  <span className="db-font-sm" style={{ color: 'var(--db-text, #212529)' }}>{displayVal}</span>
                )}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
};

export default HeaderRenderer;
