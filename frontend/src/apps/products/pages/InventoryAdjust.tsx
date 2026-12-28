/**
 * InventoryAdjust — spreadsheet-style inventory adjustment page.
 * Based on WC2 diaInvAdjust pattern: search items, see on-hand, type adjustment + reason, Apply.
 * Every adjustment flows through PendingInventoryAdjustment — one path, one audit trail.
 * No warehouse is asked for: stock runs as one warehouse until the warehouse review (Bill, 2026-09-26;
 * action 31277), and the server lands found stock in the default one (line_door._stock_warehouse).
 */
import { useCallback, useRef, useState } from "react";
import { saveCorrection, savedNotes } from "@/api/workorderApi";
import { searchItems } from "@/api/wcapi";
import "@/pages/admin/DataBrowser.css";
import { DbColumns, type DbColumnDef } from "@/apps/common/components/panels/DbColumns";

interface AdjustmentLine {
  item_id: number;
  ida: string;
  name: string;
  qty_on_hand: number;
  adjust: number;
  new_on_hand: number;
  /** What the person typed for stock that is added; blank sends none and the server values it (Q560). */
  unit_cost: string;
  reason: string;
  notes: string;
}

const REASON_CODES = [
  { value: "cycle-count", label: "Cycle Count" },
  { value: "damage", label: "Damage" },
  { value: "return", label: "Return" },
  { value: "shrinkage", label: "Shrinkage" },
  { value: "correction", label: "Correction" },
  { value: "receipt", label: "Receipt" },
  { value: "other", label: "Other" },
];

export default function InventoryAdjust() {
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<any[]>([]);
  const [lines, setLines] = useState<AdjustmentLine[]>([]);
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [message, setMessage] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);

  // Search items
  const doSearch = useCallback(async () => {
    if (!searchQuery.trim()) return;
    setLoading(true);
    try {
      const resp = await searchItems(searchQuery, { limit: 50 });
      setSearchResults(resp?.results || []);
    } catch {
      setSearchResults([]);
    }
    setLoading(false);
  }, [searchQuery]);

  // Add item to adjustment lines
  const addItem = useCallback(
    (item: any) => {
      const id = item.id || item.item_id;
      if (lines.some((l) => l.item_id === id)) return; // already in list

      const qty = item.quantity || {};
      const on_hand =
        typeof qty === "object"
          ? (qty.on_hand ?? qty.available ?? (qty.received || 0) - (qty.issued || 0) - (qty.scrapped || 0))
          : 0;

      setLines((prev) => [
        ...prev,
        {
          item_id: id,
          ida: item.ida || item.item_num || item.sku || String(id),
          name: item.name || item.description || "",
          qty_on_hand: Number(on_hand) || 0,
          adjust: 0,
          new_on_hand: Number(on_hand) || 0,
          unit_cost: "",
          reason: "cycle-count",
          notes: "",
        },
      ]);
    },
    [lines]
  );

  // Update adjustment qty for a line
  const updateAdjust = useCallback((idx: number, value: number) => {
    setLines((prev) =>
      prev.map((l, i) =>
        i === idx
          ? { ...l, adjust: value, new_on_hand: l.qty_on_hand + value }
          : l
      )
    );
  }, []);

  const updateCost = useCallback((idx: number, unit_cost: string) => {
    setLines((prev) => prev.map((l, i) => (i === idx ? { ...l, unit_cost } : l)));
  }, []);

  // Update reason for a line
  const updateReason = useCallback((idx: number, reason: string) => {
    setLines((prev) =>
      prev.map((l, i) => (i === idx ? { ...l, reason } : l))
    );
  }, []);

  // Remove a line
  const removeLine = useCallback((idx: number) => {
    setLines((prev) => prev.filter((_, i) => i !== idx));
  }, []);

  // Apply adjustments
  const applyAdjustments = useCallback(async () => {
    const toApply = lines.filter((l) => l.adjust !== 0);
    if (toApply.length === 0) {
      setMessage("No adjustments to apply.");
      return;
    }
    const unexplained = toApply.find((l) => !(l.reason || "").trim());
    if (unexplained) {
      setMessage(`An adjustment needs its reason (${unexplained.ida || unexplained.item_id}).`);
      return;
    }

    setApplying(true);
    setMessage("");

    try {
      // One count workorder of adjust lines (stock plan §16b): the server's door moves the stock.
      const saved: any = await saveCorrection(
        toApply.map((l) => ({
          item_id: l.item_id,
          line_type: "adjust" as const,
          quantity: l.adjust,
          unit_cost: l.adjust > 0 && l.unit_cost !== "" ? Number(l.unit_cost) : undefined,
          reason: [l.reason, l.notes].filter(Boolean).join(": "),
        }))
      );
      const woIda = saved?.record?.ida ?? saved?.ida ?? "";
      setMessage(`Saved as count workorder ${woIda}: ${toApply.length} adjustment(s).${savedNotes(saved)}`);
      setLines((prev) =>
        prev.map((l) => {
          const done = toApply.find((a) => a.item_id === l.item_id);
          const onHand = done ? l.qty_on_hand + l.adjust : l.qty_on_hand;
          return { ...l, qty_on_hand: onHand, adjust: 0, new_on_hand: onHand, unit_cost: "" };
        })
      );
    } catch (err: any) {
      setMessage(`Error: ${err?.response?.data?.message || err.message}`);
    }
    setApplying(false);
  }, [lines]);

  const hasChanges = lines.some((l) => l.adjust !== 0);

  // The adjustment grid: the shared list (DbColumns) with the reason and quantity in their cells.
  const adjustColumns: DbColumnDef<AdjustmentLine & { _idx: number }>[] = [
    { key: 'ida', label: 'Item', width: 120, render: (l) => <strong>{l.ida}</strong> },
    { key: 'name', label: 'Description', render: (l) => l.name },
    { key: 'reason', label: 'Reason', width: 140, render: (l) => (
        <select value={l.reason} onChange={(e) => updateReason(l._idx, e.target.value)} className="db-input"
          style={{ width: '100%', padding: '2px 6px' }} onClick={(e) => e.stopPropagation()}>
          {REASON_CODES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
        </select>
      ) },
    { key: 'qty_on_hand', label: 'Qty O/H', align: 'right', width: 80, render: (l) => l.qty_on_hand },
    { key: 'adjust', label: 'Adjust', align: 'right', width: 90, render: (l) => (
        <input type="number" value={l.adjust || ''} onChange={(e) => updateAdjust(l._idx, Number(e.target.value) || 0)}
          onClick={(e) => e.stopPropagation()} className="db-input db-font-bold"
          style={{ width: 70, padding: '2px 6px', textAlign: 'right',
                   color: l.adjust > 0 ? 'var(--db-accent-green)' : l.adjust < 0 ? 'var(--db-accent-red)' : 'var(--db-text)' }} />
      ) },
    { key: 'new_on_hand', label: 'New O/H', align: 'right', width: 80, render: (l) => (
        <span style={{ fontWeight: l.adjust !== 0 ? 600 : 400,
                       color: l.new_on_hand < 0 ? 'var(--db-accent-red)' : l.adjust !== 0 ? 'var(--db-text)' : 'var(--db-text-muted)' }}>
          {l.new_on_hand}</span>
      ) },
    { key: 'unit_cost', label: 'Unit cost', align: 'right', width: 90, render: (l) => (
        <input type="number" min={0} step="any" value={l.unit_cost} disabled={l.adjust <= 0} aria-label={`Unit cost of ${l.ida}`}
          title="For stock you add. Leave it blank for the item's average cost."
          onChange={(e) => updateCost(l._idx, e.target.value)} onClick={(e) => e.stopPropagation()}
          className="db-input w-20 text-right" />
      ) },
    { key: 'remove', label: '', width: 36, render: (l) => (
        <button onClick={(e) => { e.stopPropagation(); removeLine(l._idx); }} className="db-text-dim"
          style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: 16, padding: '0 6px' }} title="Remove">×</button>
      ) },
  ];

  return (
    <div
      className="db-root"
      data-theme="dark"
      style={{
        maxWidth: 1100,
        margin: "0 auto",
        padding: 24,
      }}
    >
      {/* Header */}
      <div className="db-flex-between" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Adjust Inventory</h1>
      </div>

      {/* Search bar */}
      <div style={{ display: "flex", gap: 8, marginBottom: 16, alignItems: "center" }}>
        <input
          ref={searchRef}
          type="text"
          placeholder="Item number or keyword..."
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && doSearch()}
          className="db-input"
          style={{ flex: 1, padding: "8px 12px", fontSize: 14 }}
        />
        <button
          onClick={doSearch}
          disabled={loading}
          className="db-btn db-btn--primary"
          style={{ padding: "8px 20px", fontSize: 14 }}
        >
          Search
        </button>
      </div>

      {/* Search results dropdown */}
      {searchResults.length > 0 && (
        <div
          className="db-panel-input"
          style={{ borderRadius: 4, marginBottom: 16, maxHeight: 200, overflowY: "auto" }}
        >
          {searchResults.map((item: any) => {
            const id = item.id || item.item_id;
            const qty = item.quantity || {};
            const onHand =
              typeof qty === "object"
                ? (qty.on_hand ?? qty.available ?? 0)
                : 0;
            return (
              <div
                key={id}
                onClick={() => {
                  addItem(item);
                  setSearchResults([]);
                  setSearchQuery("");
                  searchRef.current?.focus();
                }}
                className="db-border-bottom-light"
                style={{
                  padding: "6px 12px",
                  cursor: "pointer",
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: 13,
                }}
                onMouseOver={(e) =>
                  (e.currentTarget.style.background = "var(--db-row-hover)")
                }
                onMouseOut={(e) =>
                  (e.currentTarget.style.background = "transparent")
                }
              >
                <span className="db-font-bold" style={{ width: 120 }}>
                  {item.ida || item.sku || item.item_num}
                </span>
                <span className="db-text-muted" style={{ flex: 1 }}>
                  {item.name || item.description}
                </span>
                <span style={{ width: 60, textAlign: "right" }}>
                  {onHand}
                </span>
              </div>
            );
          })}
        </div>
      )}

      {/* Adjustment grid */}
      <div className="db-border-all" style={{ borderRadius: 4, overflow: "hidden" }}>
        <DbColumns<AdjustmentLine & { _idx: number }>
          storageKey="inventory:adjust"
          columns={adjustColumns}
          data={lines.map((l, i) => ({ ...l, _idx: i }))}
          rowKey={(l) => l.item_id}
          rowClassName={(l) => (l.adjust > 0 ? 'dg-row--up' : l.adjust < 0 ? 'dg-row--down' : undefined)}
          emptyMessage="Search for items above and add them to this list."
        />
      </div>

      {/* Footer buttons */}
      <div className="db-flex-between" style={{ marginTop: 16 }}>
        <div style={{
          fontSize: 13,
          color: message.startsWith("Error") ? "var(--db-accent-red)" : "var(--db-accent-green)",
        }}>
          {message}
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            onClick={applyAdjustments}
            disabled={!hasChanges || applying}
            className={`db-btn ${hasChanges ? "db-btn--primary" : ""} db-font-bold`}
            style={{ padding: "8px 24px", fontSize: 14 }}
          >
            {applying ? "Applying..." : "Apply"}
          </button>
          <button
            onClick={() => {
              setLines([]);
              setMessage("");
            }}
            className="db-btn"
            style={{ padding: "8px 16px", fontSize: 14 }}
          >
            Clear
          </button>
        </div>
      </div>
    </div>
  );
}
