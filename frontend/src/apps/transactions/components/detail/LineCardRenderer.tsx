/* LastChecked: 2026-08-03 | WhereUsed: DbForm | WhoCreated: Claude */
import React, { useState, useCallback, useMemo, useEffect, useRef } from 'react';
import { useDispatch } from 'react-redux';
import { useAppSelector } from '@/store/hooks';
import DataGrid from '@/components/common/DataGrid';
import { useLineCard, lineItemId } from '@/hooks/useLineCard';
import { lineFieldPath } from '@/apps/transactions/utils/lineFields';
import { useWindowManager } from '@/context/WindowManagerContext';
import { usePermissions } from '@/context/PermissionsContext';
import { showToast } from '@/store/slices/toastSlice';
import InventoryPanel from '../panels/InventoryPanel';
import MarginPanel from '../panels/MarginPanel';
import SpecPanel from '../panels/SpecPanel';
import { LinkedRecordsPanel } from '@/apps/common/components/panels/LinkedRecordsPanel';
import CollapsiblePanel from '@/apps/common/components/CollapsiblePanel';
import CommissionPanel from '../panels/CommissionPanel';
import LineContactsPanel, { type LineContact } from '../panels/LineContactsPanel';
import LandedCostPanel, { withLanded, type LandedComponent } from '../panels/LandedCostPanel';
import { TransactionItemSearch, resolveItemCode, resolveItemDescription, resolveQtyAvailable } from '../TransactionItemSearch';
import { priceLines } from '../../services/linePricing';
import type { ItemSearchResult } from '../TransactionItemSearch';
import { newLine, otherLinesWarehouse } from '../../utils/lineHelpers';
import type { LineCardSection } from '@/hooks/useDetailLayout';
import type { TransactionLine } from '../../types/transactionTypes';
import { formatCurrency } from '@/utils/stringUtils';
import { useFormatting } from '@/context/FormattingContext';
import { everyRecord } from '@/api/everyRecord';
import { refusedFrom } from '@/api/wcapi';
import LineSerialsDialog, { isSerialDocument, itemIsSerialized, serialsNotYet, type LineSerialsResult } from './LineSerialsDialog';
import ItemImage from '@/components/common/ItemImage';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface LineCardRendererProps {
  section: LineCardSection;
  data: any;
  isEditing: boolean;
  isLocked: boolean;
  onLinesChange: (lines: TransactionLine[]) => void;
  onEnterCash?: () => void;
  /** The document's model: a receipt shows planned/received, warehouse, lot and serial. */
  modelName?: string;
  /** A receipt's Spread, drawn in the landed panel. */
  onSpread?: () => void;
  spreading?: boolean;
  spreadOff?: string;
  /** The document's switch (config.defaults.features.line_contacts): the people a line names. */
  lineContacts?: boolean;
  /** Write a header field (dotted path) — a receipt's allocations.method.<comp> from the line detail. */
  onFieldChange?: (field: string, value: unknown) => void;
  /** The form's unsaved edits: a line's serial numbers are chosen on a saved document. */
  hasChanges?: boolean;
  /** Read the document again (the form's own fetch) after a command changed it. */
  onReload?: () => void;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/** Render the line card -- DataGrid with line card config, no LinesCard component */
const LineCardRenderer: React.FC<LineCardRendererProps> = ({ section, data, isEditing, isLocked, onLinesChange, onEnterCash, modelName, lineContacts, onFieldChange, onSpread, spreading, spreadOff, hasChanges, onReload }) => {
  const fmt = useFormatting();
  // Removed lines stay in the list — greyed out, struck through, zero qty —
  // until the save deletes the row. Escape a delete by closing the window.
  const lines = data?.lines || [];
  const windowManager = useWindowManager();
  // Margin is made from cost: the view is offered to a role that reads both on this document.
  const { canViewField, canEditField, viewRefusal } = usePermissions();
  const seesMargin = !!modelName && canViewField(modelName, 'lines.totals.cost') && canViewField(modelName, 'lines.totals.margin');
  const dispatch = useDispatch();
  const [showItemSearch, setShowItemSearch] = useState(false);
  const [showContacts, setShowContacts] = useState(false);
  // A receipt line's detail: its landed shares and pins (Bill, 2026-11-25: too much data for a line).
  const isReceipt = modelName === 'receipt';
  // On a receipt the line's landed detail is open from the start: it is where a Spread shows
  // (Bill, 2026-11-26: "I do not see where the changes occurred").
  const [showLineDetail, setShowLineDetail] = useState(modelName === 'receipt');
  const [methodEdited, setMethodEdited] = useState(false);
  // A save (or reload) brings the server's figures: the shares shown are current again.
  useEffect(() => { setMethodEdited(false); }, [data?.version, data?.id]);
  const isSellSide = section.family === 'sell';
  // On an invoice or receipt a serialized item's quantity is the count of its serial numbers.
  // A line carries its item's id, not its flags, so each item is read once (itemIsSerialized).
  const serialDoc = isSerialDocument(modelName);
  const [serializedItemIds, setSerializedItemIds] = useState<ReadonlySet<number>>(new Set());
  const itemsAsked = useRef(new Set<number>());
  const [serialsFor, setSerialsFor] = useState<{ lineId: number; itemId: number; itemCode: string } | null>(null);
  const noteSerialized = useCallback((itemId: number, serialized: boolean) => {
    itemsAsked.current.add(itemId);
    if (serialized) setSerializedItemIds((prev) => new Set(prev).add(itemId));
  }, []);
  const lineItemIds = serialDoc
    ? [...new Set<number>(lines.map((l: any) => lineItemId(l)).filter((id: number) => id > 0))].sort((a, b) => a - b).join(',')
    : '';
  useEffect(() => {
    for (const id of lineItemIds ? lineItemIds.split(',').map(Number) : []) {
      if (itemsAsked.current.has(id)) continue;
      itemsAsked.current.add(id);
      itemIsSerialized(id).then((serialized) => noteSerialized(id, serialized)).catch((err) => {
        itemsAsked.current.delete(id);
        dispatch(showToast({ message: `Could not read item ${id}: ${refusedFrom(err).message}`, type: 'error' }));
      });
    }
  }, [lineItemIds, noteSerialized, dispatch]);
  // Where a receipt's goods can land: the active warehouses, read once.
  const [warehouses, setWarehouses] = useState<{ id: number; code: string; name: string }[]>([]);
  useEffect(() => {
    if (!isReceipt) return;
    everyRecord('warehouse', { is_active: true })
      .then(setWarehouses)
      .catch((err) => dispatch(showToast({ message: `Could not read the warehouses: ${refusedFrom(err).message}`, type: 'error' })));
  }, [isReceipt, dispatch]);
  const sayRefused = useCallback((message: string) => { dispatch(showToast({ message, type: 'info', duration: 8000 })); }, [dispatch]);
  const openSerials = useCallback((line: any) => {
    if (!serialDoc) return;
    const notYet = serialsNotYet(modelName, line?.id, hasChanges === true);
    if (notYet) { dispatch(showToast({ message: notYet, type: 'info' })); return; }
    setSerialsFor({
      lineId: line.id,
      itemId: lineItemId(line),
      itemCode: String(line.item?.ida_item || `line ${line.line_number ?? line.id}`),
    });
  }, [serialDoc, modelName, hasChanges, dispatch]);
  const serialsSaved = useCallback((result: LineSerialsResult) => {
    const code = serialsFor?.itemCode ?? '';
    setSerialsFor(null);
    dispatch(showToast({ message: `${code}: quantity ${result.quantity}, ${result.serials.length} serial number(s)`, type: 'success' }));
    onReload?.();
  }, [serialsFor, dispatch, onReload]);
  const authUser = useAppSelector((s) => s.auth.user);
  const isStaff = authUser?.is_staff || authUser?.is_superuser || false;

  const pricingContext = useMemo(
    () => ({ customerId: data?.customer_id, priceLevel: data?.price_level }),
    [data?.customer_id, data?.price_level],
  );

  const handleAddItem = useCallback(async (item: ItemSearchResult, quantity: number) => {
    const itemId = item.id || item.item_id || item.itemId || 0;
    const itemCode = resolveItemCode(item);
    const description = resolveItemDescription(item);
    const priceLevel = data?.price_level || '';

    // Serialized, on an invoice or receipt: the line starts at 0 and its quantity comes from
    // its serial numbers after the save. Orders, quotes and purchases keep typed quantities.
    let isSerialized = false;
    if (serialDoc) {
      try {
        isSerialized = await itemIsSerialized(Number(itemId));
        noteSerialized(Number(itemId), isSerialized);
      } catch (err: any) {
        dispatch(showToast({ message: `${itemCode}: could not read the item — ${refusedFrom(err).message}`, type: 'error' }));
        return;
      }
    }

    // 2. Minimum qty — enforce item's minimum order quantity
    const minQty = Number((item as any).qty_sale_default || (item as any).qtySaleDefault || (item as any).min_order_qty || 0);
    let effectiveQty = quantity;
    if (!isSerialized && minQty > 0 && quantity < minQty) {
      effectiveQty = minQty;
      dispatch(showToast({ message: `Minimum quantity for ${itemCode} is ${minQty}. Adjusted.`, type: 'info' }));
    }

    // 1. Price and cost — the server resolves both at this quantity (resolve_price /
    //    resolve_cost); each carries the other's figure. The browser chooses neither.
    let unitPrice = 0;
    let unitCost: number | undefined;   // absent when this login may not see it: the server fills it
    try {
      const priced = await priceLines([{ item_id: Number(itemId), qty: effectiveQty }], pricingContext);
      const figures = priced.lines[0];
      unitPrice = figures.price.price;
      unitCost = isSellSide ? figures.price.unit_cost : figures.cost.unit;
      if (isSellSide && figures.price.below_margin_floor) {
        dispatch(showToast({
          message: `${itemCode}: $${unitPrice.toFixed(2)} is ${figures.price.margin_pct}% margin, below the ${figures.price.margin_floor}% floor`,
          type: 'info', duration: 5000,
        }));
      }
    } catch (err: any) {
      dispatch(showToast({ message: `${itemCode}: could not price this line — ${err?.message || 'server error'}`, type: 'error' }));
      return;
    }

    // 3. Available qty alert — warn if ordering more than available
    const available = resolveQtyAvailable(item);
    if (!isSerialized && effectiveQty > available) {
      dispatch(showToast({ message: `${itemCode}: ordering ${effectiveQty} but only ${available} available`, type: 'info' }));
    }

    // Item alert message
    const alertMsg = (item as any).alert_message || (item as any).alertMessage || '';
    if (alertMsg) {
      dispatch(showToast({ message: `${itemCode}: ${alertMsg}`, type: 'info', duration: 5000 }));
    }

    // 5. Ship-on date — calculate from need date minus lead time
    const leadTimeDays = Number((item as any).lead_time_sales || (item as any).leadTimeSales || (item as any).time_lead || 0);
    const needDate = data?.dt_needed;
    let shipOnDate: string | null = null;
    if (needDate && leadTimeDays > 0) {
      const nd = new Date(typeof needDate === 'number' ? needDate : needDate);
      if (!isNaN(nd.getTime())) {
        nd.setDate(nd.getDate() - leadTimeDays);
        shipOnDate = nd.toISOString().split('T')[0];
      }
    }

    // 6. Linked items — prompt if item has cross-references
    const hasLinks = Boolean((item as any).linked || (item as any).has_xrefs);
    if (hasLinks) {
      dispatch(showToast({ message: `${itemCode} has linked items — check XR panel`, type: 'info' }));
    }

    // Serial tracking, the ship-on date and commission are not stored on the line: each is
    // worked out from the item, the need date and the reps (the server computes commission
    // on save). Keys the line's schema does not name refuse the save (wc3, 2026-10-25).
    if (isSerialized) {
      dispatch(showToast({ message: `${itemCode} is serialized: save, then choose its serial numbers from the quantity`, type: 'info', duration: 8000 }));
    }
    const lineQty = isSerialized ? 0 : effectiveQty;
    if (shipOnDate) {
      dispatch(showToast({ message: `${itemCode}: ship on ${shipOnDate} to meet the need date`, type: 'info' }));
    }

    const warehouseId = isReceipt ? otherLinesWarehouse(lines) : null;
    if (isReceipt && !warehouseId) {
      dispatch(showToast({ message: `${itemCode}: pick the warehouse it lands in, then save`, type: 'info', duration: 8000 }));
    }
    const lineComment = (item as any).li_comment || (item as any).liComment || '';
    onLinesChange([...lines, newLine({
      sellSide: isSellSide,
      lines,
      item: {
        item_id: itemId,
        // The Item's own ida, or blank for the server to fill: a line's item ida must match
        // the Item, and itemCode can be a sku or the id (Bill, 2026-10-07: line identity).
        ida_item: (item as any).ida || '',
        description,
        unit_measure: item.unit_of_measure || item.unitOfMeasure || item.unit_measure || 'EA',
      },
      quantity: lineQty,
      unitPrice,
      unitCost,
      priceLevel,
      comment: lineComment,
      warehouseId,
    })]);
  }, [isReceipt, lines, data?.price_level, pricingContext, isSellSide, onLinesChange, dispatch, serialDoc, noteSerialized]);

  const lc = useLineCard({
    lines,
    family: section.family,
    modelName,
    isEditing,
    isLocked,
    priceLevel: data?.price_level,
    onLinesChange,
    serializedItemIds,
    onSerials: serialDoc ? openSerials : undefined,
    warehouses,
    onRefused: sayRefused,
    editsCommission: !!modelName && canEditField(modelName, 'lines.commission.reps'),
    onOpenItem: (itemId, itemCode) => {
      const path = `/item?id=${itemId}`;
      windowManager.ensureWindow(path, `Item ${itemCode || itemId}`, { maximized: false });
    },
  });


  const formatNumber = (v: number) => v.toLocaleString();

  // ── Line type toggle ─────────────────────────────────────────────
  const LINE_TYPE_OPTIONS = [
    { value: 'shipping', label: 'Ship', color: 'blue' },
    { value: 'tax',      label: 'Tax',  color: 'amber' },
    { value: 'discount', label: 'Disc', color: 'red' },
  ] as const;

  const selectedLine = lc.selectedId != null
    ? lines.find((_: any, i: number) => lc.records[i]?.id === lc.selectedId)
    : null;
  const selectedLineType = selectedLine?.line_type || 'product';

  const handleLineTypeToggle = useCallback((type: string) => {
    if (!lc.canEdit || lc.selectedId == null) return;
    const newLines = lines.map((l: any, i: number) => {
      if (lc.records[i]?.id !== lc.selectedId) return l;
      if (l._removed) return l;  // a deleted line is inert
      // Toggle: click same type reverts to product
      const newType = (l.line_type || 'product') === type ? 'product' : type;
      return { ...l, line_type: newType, _dirty: true };
    });
    onLinesChange(newLines);
  }, [lc.canEdit, lc.selectedId, lines, lc.records, onLinesChange]);

  // The people the selected line names (readme 110): the panel edits refs.contacts.
  const handleLineContacts = useCallback((contacts: LineContact[]) => {
    if (lc.selectedId == null) return;
    onLinesChange(lines.map((l: any, i: number) => (lc.records[i]?.id !== lc.selectedId || l._removed) ? l
      : { ...l, refs: { ...(l.refs || {}), contacts }, _dirty: true }));
  }, [lc.selectedId, lc.records, lines, onLinesChange]);
  // The selected line's landed share of one charge: this line only (Bill, 2026-11-25).
  const handleLanded = useCallback((comp: LandedComponent, value: number) => {
    if (!lc.canEdit || lc.selectedId == null) return;
    onLinesChange(lines.map((l: any, i: number) => (lc.records[i]?.id !== lc.selectedId || l._removed) ? l
      : withLanded(l, comp, value)));
  }, [lc.canEdit, lc.selectedId, lc.records, lines, onLinesChange]);
  // The receipt's basis for one charge: allocations.method is a dict per charge, never one word.
  const handleLandedMethod = useCallback((comp: LandedComponent, basis: string) => {
    if (!lc.canEdit || !onFieldChange) return;
    onFieldChange(`allocations.method.${comp}`, basis);
    setMethodEdited(true);
  }, [lc.canEdit, onFieldChange]);
  const selectedContactCount = Array.isArray(selectedLine?.refs?.contacts) ? selectedLine.refs.contacts.length : 0;

  // Selection-aware footer calculations
  const activeRecords = lc.selectedLineIds.size > 0
    ? lc.records.filter(r => lc.selectedLineIds.has(r.id))
    : lc.records;
  const footerQty = activeRecords.reduce((s, r) => s + (r.qty ?? 0), 0);
  const footerExtended = activeRecords.reduce((s, r) => s + (r.amount ?? 0), 0);
  const footerBacklog = activeRecords.reduce((s, r) => s + (r._hasBacklog ? r.remaining * (lc.isSellSide ? r.discounted_unit : r.unit_cost) : 0), 0);
  const selectionLabel = lc.selectedLineIds.size > 0 ? ` (${lc.selectedLineIds.size} selected)` : '';

  if (!lines.length && !isEditing) {
    return (
      <div className="text-center py-12 text-slate-400">
        <p>No line items</p>
      </div>
    );
  }

  const footerBar = (
    <div className="px-2 py-2" style={{ background: 'var(--wc-surface-alt, #f8f9fa)', borderTop: '2px solid var(--wc-border, #dee2e6)', fontSize: 'inherit' }}>
      <div className="flex items-center gap-3 mb-1">
        {/* Tools — left side (user's focus) */}
        {lc.canEdit && (
          <button type="button" onClick={() => setShowItemSearch(prev => !prev)}
            className={`px-2 py-0.5 font-medium rounded transition-colors ${showItemSearch ? 'bg-green-600 text-white' : 'text-green-600 dark:text-green-400 hover:bg-green-50 dark:hover:bg-green-900/30 border border-green-300 dark:border-green-700'}`}
            style={{ fontSize: 'inherit' }}
            title="Search and add items">+ Item</button>
        )}
        <span className="flex items-center gap-1 font-bold">
          <button type="button" data-wc-subpanel="inventory" onClick={() => lc.togglePanel('inventory')}
            className={`px-1.5 py-0.5 rounded transition-colors ${lc.activePanel === 'inventory' ? 'bg-blue-600 text-white' : 'text-slate-500 dark:text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/30'}`}
            title="Inventory lookup (L)">L</button>
          <button type="button" data-wc-subpanel="spec" onClick={() => lc.togglePanel('spec')}
            className={`px-1.5 py-0.5 rounded transition-colors ${lc.activePanel === 'spec' ? 'bg-blue-600 text-white' : 'text-slate-500 dark:text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/30'}`}
            title="Specification (S)">S</button>
          {!viewRefusal('item_xref') && (
            <button type="button" data-wc-subpanel="xref" onClick={() => lc.togglePanel('xref')}
              className={`px-1.5 py-0.5 rounded transition-colors ${lc.activePanel === 'xref' ? 'bg-blue-600 text-white' : 'text-slate-500 dark:text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/30'}`}
              title="Cross-references (XR)">XR</button>
          )}
          {seesMargin && (
            <button type="button" data-wc-subpanel="margin" onClick={() => lc.togglePanel('margin')}
              className={`px-1.5 py-0.5 rounded transition-colors ${lc.activePanel === 'margin' ? 'bg-green-600 text-white' : 'text-slate-500 dark:text-slate-400 hover:text-green-600 hover:bg-green-50 dark:hover:bg-green-900/30'}`}
              title="Margin view (M)">M</button>
          )}
          {isSellSide && isStaff && (
            <button type="button" onClick={() => lc.setShowCommission(!lc.showCommission)}
              className={`px-1.5 py-0.5 rounded transition-colors ${lc.showCommission ? 'bg-purple-600 text-white' : 'text-slate-500 dark:text-slate-400 hover:text-purple-600 hover:bg-purple-50 dark:hover:bg-purple-900/30'}`}
              title="Commission columns (C)">C</button>
          )}
          {lineContacts && (
            <button type="button" data-wc-subpanel="contacts" onClick={() => setShowContacts((v) => !v)}
              className={`px-1.5 py-0.5 rounded transition-colors ${showContacts ? 'bg-blue-600 text-white' : 'text-slate-500 dark:text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/30'}`}
              title="Contacts on the selected line: warranty holder and other roles">
              P{selectedContactCount > 0 ? selectedContactCount : ''}</button>
          )}
        </span>
        {lc.selectedId != null && (
          <span className="flex items-center gap-1 ml-1">
            <button type="button" data-wc-subpanel={isReceipt ? 'line-detail' : undefined}
              onClick={() => { if (isReceipt) { setShowLineDetail((v) => !v); return; } const line = lc.records.find(r => r.id === lc.selectedId); if (line?._line) lc.setSelectedId(line.id); }}
              className={`px-1.5 py-0.5 rounded ${isReceipt && showLineDetail ? 'bg-blue-600 text-white' : 'text-slate-500 hover:text-blue-600 hover:bg-blue-50'}`}
              title={isReceipt ? 'Line detail: landed (freight, duty, handling, vat), method, unallocated' : 'Edit line details'}>{isReceipt ? 'landed' : 'edit'}</button>
            {lc.canEdit && (
              <button type="button" onClick={() => {
                // Mark every selected line removed in one pass. At save,
                // unsaved lines vanish; persisted lines go over the wire
                // marked `_delete` for the backend to delete.
                const ids = lc.selectedLineIds;
                onLinesChange?.(lines.map((l: any, i: number) =>
                  ids.has(lc.records[i]?.id) ? { ...l, _removed: true } : l));
                lc.setSelectedLineIds(new Set());
              }}
                className="px-1.5 py-0.5 text-slate-500 dark:text-slate-400 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-900/30 rounded" title="Delete selected (Del)">del</button>
            )}
          </span>
        )}
        {lc.canEdit && lc.selectedId != null && (
          <span className="flex items-center gap-0.5 ml-1">
            <span className="text-slate-400 dark:text-slate-500 mr-0.5">Type:</span>
            {LINE_TYPE_OPTIONS.map(opt => {
              const isActive = selectedLineType === opt.value;
              const colorMap = { blue: 'bg-blue-500 text-white', amber: 'bg-amber-500 text-white', red: 'bg-red-500 text-white' };
              const hoverMap = { blue: 'hover:bg-blue-50 hover:text-blue-600', amber: 'hover:bg-amber-50 hover:text-amber-600', red: 'hover:bg-red-50 hover:text-red-600' };
              return (
                <button key={opt.value} type="button" onClick={() => handleLineTypeToggle(opt.value)}
                  className={`px-1.5 py-0.5 rounded transition-colors border-b-2 ${
                    isActive
                      ? `${colorMap[opt.color]} border-${opt.color}-700`
                      : `text-slate-500 dark:text-slate-400 border-transparent ${hoverMap[opt.color]}`
                  }`}
                  title={`${isActive ? 'Revert to product' : `Mark as ${opt.value}`} line`}>
                  {opt.label}
                </button>
              );
            })}
          </span>
        )}
        {/* View mode toggle */}
        <span className="flex items-center gap-0.5 ml-2 border-l border-slate-300 dark:border-slate-600 pl-2">
          {(['list', 'cards', 'detail'] as const).map(mode => (
            <button key={mode} type="button" onClick={() => lc.setViewMode(mode)}
              className={`px-1.5 py-0.5 rounded transition-colors text-xs ${
                lc.viewMode === mode
                  ? 'bg-slate-600 text-white'
                  : 'text-slate-400 dark:text-slate-500 hover:text-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800'
              }`}
              title={`${mode} view`}>
              {mode === 'list' ? '☰' : mode === 'cards' ? '▦' : '▤'}
            </button>
          ))}
        </span>
        {/* Line summary — right side */}
        <span className="flex-1" />
        <span className="font-medium text-[var(--wc-text-muted,#6c757d)]">Lns: {lc.lineCount}</span>
        <span className="text-[var(--wc-text-muted,#6c757d)]">Items: {formatNumber(footerQty)}</span>
        {selectionLabel && <span className="text-blue-600 font-medium">{selectionLabel}</span>}
      </div>
      <div className="flex items-center gap-2 italic justify-end" style={{ fontSize: 'inherit' }}>
        {/* Reads as a sum: lines + tax + ship + other = total. "total" was the lines alone, so an
            invoice of $116.17 read $104.65 (1054-inv, Bill 2026-10-27). */}
        <span className="text-slate-400 dark:text-slate-500">lines:</span>
        <span className="font-mono text-slate-600 dark:text-slate-300 w-16 text-right">{formatCurrency(footerExtended, fmt)}</span>
        <span className="text-slate-400 dark:text-slate-500">tax:</span>
        <span className="font-mono text-slate-600 dark:text-slate-300 w-14 text-right">{formatCurrency(data?.totals?.tax ?? 0, fmt)}</span>
        <span className="text-slate-400 dark:text-slate-500">ship:</span>
        <span className="font-mono text-slate-600 dark:text-slate-300 w-14 text-right">{formatCurrency(data?.totals?.shipping ?? 0, fmt)}</span>
        <span className="text-slate-400 dark:text-slate-500">other:</span>
        <span className="font-mono text-slate-600 dark:text-slate-300 w-14 text-right">{formatCurrency(data?.totals?.other ?? 0, fmt)}</span>
        {lc.showCommission && isStaff && (
          <>
            <span className="text-purple-400 dark:text-purple-300">comm:</span>
            <span className="font-mono text-purple-600 dark:text-purple-300 w-14 text-right">{formatCurrency(data?.commission?.total ?? 0, fmt)}</span>
          </>
        )}
        <span className="text-slate-300 dark:text-slate-600 not-italic">|</span>
        {onEnterCash ? (
          <>
            <button
              type="button"
              onClick={onEnterCash}
              className="not-italic px-2 py-0.5 font-medium rounded bg-green-50 dark:bg-green-900/30 text-green-700 dark:text-green-400 hover:bg-green-100 dark:hover:bg-green-900/50 border border-green-200 dark:border-green-700 transition-colors"
              style={{ fontSize: 'inherit' }}
              title="Enter a cash entry or apply an existing one"
            >
              Cash
            </button>
            <span
              className="font-mono text-green-700 dark:text-green-400 min-w-[4rem] whitespace-nowrap text-right not-italic cursor-default"
              title={`Paid: ${formatCurrency(data?.totals?.received ?? 0, fmt)}\nBalance: ${formatCurrency(data?.totals?.balance ?? 0, fmt)}`}
            >
              <span className="text-slate-400 dark:text-slate-500 italic mr-0.5" style={{ fontSize: '0.85em' }}>bal:</span>
              {formatCurrency(data?.totals?.balance ?? 0, fmt)}
            </span>
          </>
        ) : (
          <>
            <span className="text-slate-500 dark:text-slate-400">deposit:</span>
            <span className="font-mono font-medium text-slate-800 dark:text-slate-200 w-16 text-right">{formatCurrency(data?.totals?.deposit ?? 0, fmt)}</span>
          </>
        )}
        {footerBacklog > 0 && (
          <>
            <span className="text-red-500 dark:text-red-400">backlog:</span>
            <span className="font-mono font-medium text-red-600 dark:text-red-400 min-w-[4rem] whitespace-nowrap text-right">{formatCurrency(footerBacklog, fmt)}</span>
          </>
        )}
        <span className="text-slate-700 dark:text-slate-200 not-italic font-semibold">total:</span>
        <span className="font-bold text-slate-900 dark:text-white w-24 text-right not-italic"
              title="The document's total — the server's as saved; while editing, the browser's by the same rule">{formatCurrency(data?.totals?.total ?? footerExtended, fmt)}</span>
      </div>
    </div>
  );

  const selectedItemId: number | null = lc.selectedLineRecord?._itemId ?? null;
  const selectedCode = lc.selectedLineRecord?.item_code ?? '';
  const needsLine = (lc.activePanel === 'spec' || lc.activePanel === 'xref') && !selectedItemId;
  const subPanelLabel = lc.activePanel === 'inventory' ? 'Inventory'
    : `${lc.activePanel === 'spec' ? 'Spec' : 'XRef'}${selectedCode ? ` ${selectedCode}` : ''}`;

  const panelContent = (
    <>
      {showItemSearch && lc.canEdit && (
        <div className="border-t-2 border-green-300 p-3" style={{ background: 'var(--db-surface, #fff)' }}>
          <TransactionItemSearch
            onAddItem={handleAddItem}
            useCost={!isSellSide}
            pricing={pricingContext}
            defaultQuantity={1}
          />
        </div>
      )}
      {seesMargin && lc.activePanel === 'margin' && (
        <MarginPanel lines={lines} selectedIds={lc.selectedLineIds} isSellSide={lc.isSellSide} />
      )}
      {lc.showCommission && isSellSide && (
        <div className="border-t border-purple-200 max-h-[300px] overflow-y-auto" style={{ background: 'var(--db-surface, #fff)' }}>
          <CommissionPanel lines={lines} selectedIds={lc.selectedLineIds} />
        </div>
      )}
      {showContacts && lineContacts && (
        <CollapsiblePanel key={`contacts-${lc.selectedId ?? ''}`} collapsible={false}
          label={`Contacts${lc.selectedLineRecord?.item_code ? ` ${lc.selectedLineRecord.item_code}` : ''}`}>
          <LineContactsPanel line={selectedLine && !selectedLine._removed ? selectedLine : null}
            canEdit={lc.canEdit} onChange={handleLineContacts} />
        </CollapsiblePanel>
      )}
      {isReceipt && showLineDetail && (
        <CollapsiblePanel key={`line-detail-${lc.selectedId ?? ''}`} collapsible={false}
          label={`Line detail${lc.selectedLineRecord?.item_code ? ` ${lc.selectedLineRecord.item_code}` : ''}`}>
          <LandedCostPanel line={selectedLine ?? null} allocations={data?.allocations}
            unallocated={data?.totals?.unallocated}
            canEditLine={lc.canEdit} canEditMethod={lc.canEdit && !!onFieldChange}
            formatMoney={(v) => formatCurrency(v, fmt)}
            changed={methodEdited || lines.some((l: any) => l?._dirty || l?._removed)}
            onLanded={handleLanded} onMethod={handleLandedMethod}
            onSpread={onSpread} spreading={spreading} spreadOff={spreadOff} />
        </CollapsiblePanel>
      )}
      {lc.activePanel !== 'none' && lc.activePanel !== 'margin' && (
        // A frame per sub-panel and item: a count declared by one never shows on another.
        <CollapsiblePanel key={`${lc.activePanel}-${selectedItemId ?? ''}`} collapsible={false} label={subPanelLabel}
          status={needsLine ? { empty: true, emptyText: 'Select a line to see its item' } : undefined}>
          {/* The one scroller: the frame's label and the panel's column labels stay put */}
          <div className="max-h-[250px] overflow-y-auto">
            {lc.activePanel === 'inventory' && <InventoryPanel itemIds={lc.inventoryItemIds} />}
            {lc.activePanel === 'spec' && selectedItemId && <SpecPanel itemId={selectedItemId} />}
            {lc.activePanel === 'xref' && selectedItemId && (
              <LinkedRecordsPanel linkedModel="item_xref" parentModel="item" parentId={selectedItemId}
                byField="item_id" editable={false} title="Cross references" defaultCollapsed={false} />
            )}
          </div>
        </CollapsiblePanel>
      )}
    </>
  );

  const fieldPath = (rec: any, column: string) => lineFieldPath(lc.records.indexOf(rec), column);

  // ── Cards view ───────────────────────────────────────────────────
  const cardsView = (
    <div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: 8, padding: 8 }}>
        {lc.records.map((r: any) => {
          const isSelected = lc.selectedId === r.id;
          return (
            <div key={r.id}
              onClick={() => { lc.setSelectedId(r.id); lc.setSelectedLineIds(new Set([r.id])); }}
              style={{
                border: `2px solid ${isSelected ? 'var(--wc-accent, #2563eb)' : 'var(--wc-border, #dee2e6)'}`,
                borderRadius: 6, background: 'var(--wc-surface, #fff)', cursor: 'pointer',
                overflow: 'hidden', transition: 'border-color 0.15s',
              }}>
              <ItemImage
                ida={r.image_ida}
                size="md"
                style={{ width: '100%', height: 140, objectFit: 'contain', background: '#f8f9fa', borderBottom: '1px solid var(--wc-border, #dee2e6)' }}
              />
              <div style={{ padding: '6px 8px', fontSize: 'inherit' }}>
                <div style={{ fontWeight: 600, fontSize: '0.9em' }}>{r.item_code}</div>
                <div style={{ fontSize: '0.8em', color: 'var(--wc-text-muted, #6c757d)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.description}</div>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 4, fontSize: '0.85em' }}>
                  <span>qty: {r.qty}</span>
                  <span style={{ fontWeight: 600 }}>{formatCurrency(r.amount, fmt)}</span>
                </div>
              </div>
            </div>
          );
        })}
      </div>
      {footerBar}
      {panelContent}
    </div>
  );

  // ── Detail view (list + side panel) ─────────────────────────────
  const selectedRec = lc.records.find((r: any) => r.id === lc.selectedId);
  const detailView = (
    <div style={{ display: 'flex', gap: 0, minHeight: 200 }}>
      <div style={{ flex: '1 1 50%', overflow: 'auto' }}>
        <DataGrid
          hideToolbar
          disableReorder
          records={lc.activePanel === 'margin' ? [] : lc.records}
          columns={lc.richColumns.map(c => c.name)}
          richColumns={lc.richColumns}
          colWidths={lc.colWidths}
          colorRules={lc.colorRules}
          fieldBehaviors={lc.fieldBehaviors}
      formatting={fmt}
          selectedId={lc.selectedId}
          selectedRowIds={lc.selectedLineIds}
          sort={null}
          onSelectRecord={(id) => { lc.setSelectedId(id); if (id != null) lc.setSelectedLineIds(new Set([id])); }}
          onToggleRow={(id) => { lc.setSelectedLineIds(prev => { const n = new Set(prev); if (n.has(id)) { n.delete(id); } else { n.add(id); } return n; }); }}
          onSelectAll={() => { lc.setSelectedLineIds(new Set(lc.records.map(r => r.id).filter((id): id is number => id != null))); }}
          onClearSelection={() => lc.setSelectedLineIds(new Set())}
          onSort={() => {}}
          onColumnDrop={() => {}}
          onResizeStart={() => {}}
          onCellEdit={lc.canEdit ? lc.handleCellEdit : undefined}
          fieldPath={fieldPath}
          numId={(v: unknown) => typeof v === 'number' ? v : null}
          theme={lc.theme}
          fontSize={undefined}
          footerBar={footerBar}
          panelContent={panelContent}
          onHeaderClick={lc.canEdit ? lc.openBulkEdit : undefined}
          headerEditField={lc.bulkEditField}
          headerEditValue={lc.bulkEditValue}
          onHeaderEditChange={lc.setBulkEditValue}
          onHeaderEditApply={lc.applyBulkEdit}
          onHeaderEditCancel={lc.cancelBulkEdit}
        />
      </div>
      {selectedRec && (
        <div style={{ flex: '0 0 240px', borderLeft: '1px solid var(--wc-border, #dee2e6)', background: 'var(--wc-surface, #fff)', padding: 8, overflow: 'auto' }}>
          <ItemImage
            ida={selectedRec.image_ida}
            size="md"
            style={{ width: '100%', maxHeight: 200, objectFit: 'contain', borderRadius: 4, background: '#f8f9fa', marginBottom: 8 }}
          />
          <div style={{ fontSize: '0.9em' }}>
            <div style={{ fontWeight: 700 }}>{selectedRec.item_code}</div>
            <div style={{ color: 'var(--wc-text-muted, #6c757d)', fontSize: '0.85em', marginTop: 2 }}>{selectedRec.description}</div>
            <div style={{ marginTop: 8, display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '2px 8px', fontSize: '0.85em' }}>
              <span style={{ color: 'var(--wc-text-muted)' }}>qty</span><span>{selectedRec.qty}</span>
              <span style={{ color: 'var(--wc-text-muted)' }}>unit</span><span>{formatCurrency(isSellSide ? selectedRec.unit_price : selectedRec.unit_cost, fmt)}</span>
              <span style={{ color: 'var(--wc-text-muted)' }}>amount</span><span style={{ fontWeight: 600 }}>{formatCurrency(selectedRec.amount, fmt)}</span>
              {isSellSide && selectedRec.discount_pct > 0 && (
                <><span style={{ color: 'var(--wc-text-muted)' }}>disc</span><span>{selectedRec.discount_pct}%</span></>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );

  // ── List view (default DataGrid) ────────────────────────────────
  const listView = (
    <DataGrid
      hideToolbar
      disableReorder
      records={lc.activePanel === 'margin' ? [] : lc.records}
      columns={lc.richColumns.map(c => c.name)}
      richColumns={lc.richColumns}
      colWidths={lc.colWidths}
      colorRules={lc.colorRules}
      fieldBehaviors={lc.fieldBehaviors}
      formatting={fmt}
      selectedId={lc.selectedId}
      selectedRowIds={lc.selectedLineIds}
      sort={null}
      onSelectRecord={(id) => { lc.setSelectedId(id); if (id != null) lc.setSelectedLineIds(new Set([id])); }}
      onToggleRow={(id) => { lc.setSelectedLineIds(prev => { const n = new Set(prev); if (n.has(id)) { n.delete(id); } else { n.add(id); } return n; }); }}
      onSelectAll={() => { lc.setSelectedLineIds(new Set(lc.records.map(r => r.id).filter((id): id is number => id != null))); }}
      onClearSelection={() => lc.setSelectedLineIds(new Set())}
      onSort={() => {}}
      onColumnDrop={() => {}}
      onResizeStart={() => {}}
      onCellEdit={lc.canEdit ? lc.handleCellEdit : undefined}
      fieldPath={fieldPath}
      numId={(v: unknown) => typeof v === 'number' ? v : null}
      theme={lc.theme}
      fontSize={undefined}
      footerBar={footerBar}
      panelContent={panelContent}
      onHeaderClick={lc.canEdit ? lc.openBulkEdit : undefined}
      headerEditField={lc.bulkEditField}
      headerEditValue={lc.bulkEditValue}
      onHeaderEditChange={lc.setBulkEditValue}
      onHeaderEditApply={lc.applyBulkEdit}
      onHeaderEditCancel={lc.cancelBulkEdit}
    />
  );

  return (
    <div data-wc="line-cards">
      {lc.viewMode === 'cards' ? cardsView : lc.viewMode === 'detail' ? detailView : listView}
      {lc.imagePopup}
      {lc.itemCard}
      {serialsFor && serialDoc && (
        <LineSerialsDialog mode={modelName} lineId={serialsFor.lineId} itemId={serialsFor.itemId} itemCode={serialsFor.itemCode}
          onCancel={() => setSerialsFor(null)} onSaved={serialsSaved} />
      )}
    </div>
  );
};

export default LineCardRenderer;
