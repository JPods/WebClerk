/**
 * LookupWidget — a foreign key found by search. Shows the record's name; typing searches
 * the model; a miss offers to add the typed name through the door.
 *
 * A lookup whose behavior says pick: list (terms) is a code list: a dozen records a person
 * picks from a select, never searches (Bill, 2026-11-05). The list is the model's active records.
 * An ida-valued lookup on a big table (item_ida) is still a search, by ida.
 */
import React, { useState, useEffect, useRef, useCallback } from "react";
import type { WidgetProps } from "./types";
import { getRecord, getRecords, refusedFrom } from "@/api/wcapi";
import { makeIn } from "@/services/madeIn";
import { ORGS, useAddOrg } from "@/hooks/useAddOrg";
import { useMayView } from "@/context/PermissionsContext";

const s = "w-full px-1.5 py-0.5 text-[inherit] border border-gray-300 rounded bg-white dark:bg-gray-800 dark:border-gray-600 dark:text-white disabled:opacity-60";
/** A name as text: an i18n object ({en: "..."}) gives its first string, never "[object Object]". */
export const asText = (v: any): string =>
  typeof v === "string" ? v
  : v && typeof v === "object" && !Array.isArray(v) ? String(Object.values(v).find(x => typeof x === "string") ?? "")
  : v == null ? "" : String(v);
/** The found record's name: what the behavior names (display), else the first of display_name,
 *  attention (a contact), name, company, email, ida — never a bare id while a word exists. */
export const nameOf = (rec: any, display?: string): string =>
  (display ? asText(rec?.[display]) : "")
  || asText(rec?.display_name) || asText(rec?.attention) || asText(rec?.name) || asText(rec?.company)
  || asText(rec?.email) || asText(rec?.ida) || (rec?.id ? `#${rec.id}` : "");   // a document is its ida; its company snapshot comes after

export const LookupWidget: React.FC<WidgetProps> = ({ name, value: v, onChange, disabled, model = "", valueField = "id", displayField, pick, mayAdd = true, className, mode }) => {
  const shown = (rec: any) => nameOf(rec, displayField);
  const [query, setQuery] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [results, setResults] = useState<any[]>([]);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [addError, setAddError] = useState("");
  const [searchError, setSearchError] = useState("");
  const addOrg = useAddOrg();
  const timerRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  const wrapRef = useRef<HTMLDivElement>(null);
  const isList = pick === "list";
  const [list, setList] = useState<any[]>([]);
  const { mayView, loading: accessLoading } = useMayView();

  // A code list: every active record of the model, once
  useEffect(() => {
    if (!isList || !model || accessLoading || !mayView(model)) return;
    getRecords(model, { limit: 200 }).then((res: any) => setList((res?.results || []).filter((r: any) => r.is_active !== false)))
      .catch(() => setList([]));
  }, [isList, model, accessLoading, mayView]);

  // The name behind the value, on mount or when it changes: by id, or by ida (a term)
  useEffect(() => {
    if (!v) { setDisplayName(""); return; }
    if (typeof v === "object") { setDisplayName(shown(v)); return; }
    if (accessLoading) return;
    // A model this login does not view is not asked for: the value stands for itself, as it does when the read is refused.
    if (!mayView(model)) { setDisplayName(valueField === "ida" ? String(v) : `#${v}`); return; }
    if (valueField === "ida") {
      getRecords(model, { ida: String(v), limit: 1 }).then((res: any) => { const rec = res?.results?.[0]; setDisplayName(rec ? shown(rec) : String(v)); }).catch(() => setDisplayName(String(v)));
      return;
    }
    // One this login may not read is shown by its number, never as an empty field.
    getRecord(model, Number(v)).then((res: any) => setDisplayName(res?.record ? shown(res.record) : `#${v}`)).catch(() => setDisplayName(`#${v}`));
  }, [v, model, valueField, accessLoading, mayView]);

  const doSearch = useCallback((q: string) => {
    if (q.length < 2) { setResults([]); return; }
    setLoading(true); setSearchError("");
    getRecords(model, { keyword: q, limit: 10 }).then((res: any) => { setResults(res?.results || []); setOpen(true); })
      .catch((err) => { setResults([]); setSearchError(refusedFrom(err).message); setOpen(true); }).finally(() => setLoading(false));
  }, [model]);

  const handleInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const q = e.target.value;
    setQuery(q); setDisplayName(""); onChange(null);   // the FK clears until they pick
    clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => doSearch(q), 250);
  };
  const handleSelect = (rec: any) => { onChange(valueField === "ida" ? rec.ida : rec.id); setDisplayName(shown(rec)); setQuery(""); setOpen(false); };
  // + Add: the typed text names the new record and this field takes it. An org opens in its own
  // window to be filled in and saved as its own record (hooks/useAddOrg).
  const handleAddNew = async () => {
    try {
      if (ORGS.includes(model)) { handleSelect(await addOrg(model, query)); return; }
      const values: Record<string, any> = {};
      if (model === "contact") {
        const parts = query.trim().split(/\s+/);
        values.name_first = parts[0] || query; values.name_last = parts.slice(1).join(" ") || "";
      } else values.name = query;
      const made = await makeIn(model, null, values);
      if (made?.id) handleSelect({ ...(made.record || {}), ...values, id: made.id });
    } catch (err: any) {
      setAddError(err?.response?.data?.message || err?.message || String(err));
    }
  };
  useEffect(() => {
    const handler = (e: MouseEvent) => { if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  if (mode === "print") return <span className="text-[inherit]">{displayName || (v ? (valueField === "ida" ? String(v) : `#${v}`) : "—")}</span>;
  if (isList) {
    const current = v == null ? "" : String(v);
    return (
      <select name={name} className={className || s} value={current} disabled={disabled}
        onChange={e => onChange(!e.target.value ? null : valueField === "ida" ? e.target.value : Number(e.target.value))}>
        <option value="">--</option>
        {list.map(r => <option key={r[valueField]} value={String(r[valueField])}>{shown(r)}</option>)}
        {current && !list.some(r => String(r[valueField]) === current) && <option value={current}>{displayName || current}</option>}
      </select>
    );
  }
  return (
    <div ref={wrapRef} style={{ position: "relative", width: "100%" }}>
      <input name={name} className={className || s} value={displayName || query}
        onChange={handleInput}
        onFocus={() => { if (displayName) { setQuery(displayName); setDisplayName(""); } }}
        placeholder={`search ${model}...`} disabled={disabled} />
      {open && (results.length > 0 || (query.length >= 2 && !loading)) && (
        <div className="db-lookup-dropdown">
          {results.map(r => (
            <div key={r.id} className="db-lookup-option" onClick={() => handleSelect(r)}>
              <span className="db-lookup-name">{shown(r)}</span>
              {r.email && <span className="db-lookup-hint">{r.email}</span>}
            </div>
          ))}
          {results.length === 0 && <div className="db-lookup-empty">{searchError ? `The search failed: ${searchError}` : "No matches"}</div>}
          {mayAdd && <div className="db-lookup-add" onClick={handleAddNew}>+ Add "{query}"</div>}
          {addError && <div className="db-lookup-empty" data-wc="lookup-add-refused">Could not add: {addError}</div>}
        </div>
      )}
    </div>
  );
};
