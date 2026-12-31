/**
 * ContactSelectWidget — multi-contact picker with chips.
 *
 * assigned_to is an array of {id, ida, attention}: a person is assigned by attention, with ida
 * and id (Bill, 2026-11-28). First entry is the Responsible Person.
 * Label-as-select: the field name IS the add-contact dropdown; it offers staff.
 * Any contact may be assigned (Bill, 2026-11-28): the search box beside it finds
 * a contact of any organization by keyword.
 * Chips below show assigned contacts — click name to open record.
 */
import { useState, useEffect, useCallback } from "react";
import type { WidgetProps } from "./types";
import { getRecords } from "../../api/wcapi";
import { useAppSelector } from "@/store/hooks";

const chipClass =
  "inline-flex items-center rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-semibold text-indigo-700 ring-1 ring-indigo-200 dark:bg-indigo-500/10 dark:text-indigo-100 dark:ring-indigo-500/40";

type AssignEntry = { id?: number; ida?: string; attention?: string };
type Found = { id: number; ida: string; attention: string; company: string };

/** The attention a contact is shown and assigned by. */
export function contactAttention(r: any): string {
  return r?.attention || `${r?.name_first || ''} ${r?.name_last || ''}`.trim() || `Contact #${r?.id}`;
}

const SEARCH_MIN = 2;      // characters before a search is sent
const SEARCH_WAIT_MS = 250;
const SEARCH_LIMIT = 20;

function parseValue(value: any): AssignEntry[] {
  if (!value) return [];

  if (Array.isArray(value)) {
    return value.map(v =>
      typeof v === "string" ? { attention: v } :
      (v && typeof v === "object") ? { id: v.id ? Number(v.id) : undefined, ida: v.ida ? String(v.ida) : undefined, attention: v.attention } :
      { attention: String(v) }
    ).filter(e => e.attention || e.id);
  }

  if (typeof value === "string") {
    try {
      const parsed = JSON.parse(value.replace(/'/g, '"'));
      return parseValue(parsed);
    } catch { /* no-op */ }
    return [{ attention: value }];
  }

  if (typeof value === "object" && (value.id || value.attention)) {
    return parseValue([value]);
  }

  return [];
}

export const ContactSelectWidget: React.FC<WidgetProps> = ({
  name, value, onChange, disabled, mode, record,
}) => {
  const entries = parseValue(value);
  const [options, setOptions] = useState<{ id: string; ida: string; label: string }[]>([]);
  // A portal login (a vendor reading a card of its Kanban) is not shown who the company's staff are: asked, the
  // server refuses the filter (400 field_not_viewable). Its widget does not ask (defect 34).
  const isPortal = useAppSelector((s) => s.auth.user?.is_portal === true);

  useEffect(() => {
    (async () => {
      const seen = new Map<string, { ida: string; label: string }>();

      // Source 1: is_staff contacts
      try {
        const res = isPortal ? null : await getRecords('contact', { is_staff: true, is_active: true, limit: 200 }) as any;
        for (const r of (res?.results || [])) {
          seen.set(String(r.id), { ida: String(r.ida ?? ''), label: contactAttention(r) });
        }
      } catch { /* no-op */ }

      // Source 2: active project prefs.assigned_to
      try {
        const projRes = await getRecords('project', { status__in: 'open,in-progress', limit: 5 }) as any;
        for (const proj of (projRes?.results || [])) {
          const arr = proj?.prefs?.assigned_to;
          if (Array.isArray(arr)) {
            for (const a of arr) {
              if (a.id && !seen.has(String(a.id))) {
                seen.set(String(a.id), { ida: String(a.ida ?? ''), label: a.attention || a.name || a.label || `Contact #${a.id}` });
              }
            }
          }
        }
      } catch { /* no-op */ }

      // Source 3: current record's prefs.assigned_to
      const recArr = record?.prefs?.assigned_to;
      if (Array.isArray(recArr)) {
        for (const a of recArr) {
          if (a.id && !seen.has(String(a.id))) {
            seen.set(String(a.id), { ida: String(a.ida ?? ''), label: a.attention || a.name || a.label || `Contact #${a.id}` });
          }
        }
      }

      setOptions(Array.from(seen.entries()).map(([id, o]) => ({ id, ...o })));
    })();
  }, [record, isPortal]);

  // Any contact, by keyword. The last search asked is the one shown.
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Found[] | null>(null);
  useEffect(() => {
    const q = query.trim();
    if (q.length < SEARCH_MIN) { setFound(null); return; }
    let current = true;
    const timer = setTimeout(async () => {
      try {
        const res = await getRecords('contact', { keyword: q, is_active: true, limit: SEARCH_LIMIT }) as any;
        if (current) {
          setFound((res?.results || []).map((r: any) => ({
            id: Number(r.id), ida: String(r.ida ?? ''), attention: contactAttention(r),
            company: typeof r.company === 'string' ? r.company : '',
          })));
        }
      } catch {
        if (current) setFound([]);
      }
    }, SEARCH_WAIT_MS);
    return () => { current = false; clearTimeout(timer); };
  }, [query]);

  // Open a contact record — by id directly, by name search if no id
  const handleOpenContact = useCallback((e: AssignEntry) => {
    if (e.id) {
      window.open(`/contact/${e.id}`, '_blank');
    } else if (e.attention) {
      // A person the server could not match to one contact: search by the attention given
      getRecords('contact', { keyword: e.attention, is_active: true, limit: 5 }).then((res: any) => {
        const matches = res?.results || [];
        if (matches.length >= 1) {
          window.open(`/contact/${matches[0].id}`, '_blank');
        } else {
          alert(`No active contact found for "${e.attention}".`);
        }
      }).catch(() => { alert(`Could not search for "${e.attention}".`); });
    }
  }, []);

  if (mode === "print") {
    return <span className="text-[inherit]">{entries.map(e => e.attention || `#${e.id}`).join(", ") || "—"}</span>;
  }

  // Shared chip renderer — click name opens contact, always clickable
  const renderChip = (e: AssignEntry, i: number, showRemove: boolean) => (
    <span key={e.id || e.attention || i} className={chipClass}>
      {i === 0 && entries.length > 1 && <span title="Responsible Person" className="mr-1">★</span>}
      <span
        style={{ cursor: 'pointer', textDecoration: 'underline', textDecorationStyle: 'dotted' as const }}
        onClick={(ev) => { ev.stopPropagation(); handleOpenContact(e); }}
        title={[e.attention || 'contact', e.ida && `ida ${e.ida}`, e.id && `id ${e.id}`].filter(Boolean).join(' · ')}
      >{e.attention || `#${e.id}`}</span>
      {showRemove && (
        <button type="button" className="ml-1 text-indigo-500 hover:text-rose-500"
          onClick={(ev) => { ev.stopPropagation(); onChange(entries.filter((_, j) => j !== i)); }}>×</button>
      )}
    </span>
  );

  // Display mode
  if (disabled) {
    return (
      <div>
        <div className="font-mono text-[0.85em] mb-0.5 text-indigo-600 dark:text-indigo-400 font-semibold">{name}</div>
        <div className="flex flex-wrap gap-1 min-h-[20px]">
          {entries.length === 0 && <span className="text-gray-400 text-[inherit]">—</span>}
          {entries.map((e, i) => renderChip(e, i, false))}
        </div>
      </div>
    );
  }

  // Edit mode — label-as-select for adding, chips for current
  const add = (contactId: string) => {
    if (!contactId) return;
    const opt = options.find(o => o.id === contactId);
    if (!opt) return;
    if (entries.some(e => String(e.id) === contactId)) return;
    onChange([...entries, { id: Number(contactId), ida: opt.ida, attention: opt.label }]);
  };
  const addFound = (c: Found) => {
    if (!entries.some(e => Number(e.id) === c.id)) onChange([...entries, { id: c.id, ida: c.ida, attention: c.attention }]);
    setQuery("");
  };
  const offered = (found || []).filter(c => !entries.some(e => Number(e.id) === c.id));

  return (
    <div>
      <select
        name={name}
        value=""
        onChange={e => add(e.target.value)}
        className="font-mono text-[0.85em] mb-0.5 bg-transparent border-none cursor-pointer text-indigo-600 dark:text-indigo-400 font-semibold outline-none"
        style={{ fontSize: 'inherit', padding: 0 }}
      >
        <option value="">{name}</option>
        {options
          .filter(o => !entries.some(e => String(e.id) === o.id))
          .map(o => <option key={o.id} value={o.id}>{o.label}</option>)
        }
      </select>
      <input
        type="search"
        value={query}
        onChange={e => setQuery(e.target.value)}
        placeholder="any contact"
        aria-label={`${name}: search any contact`}
        className="ml-2 w-28 px-1 py-0 text-[0.85em] border border-gray-300 rounded bg-white dark:bg-gray-800 dark:border-gray-600 dark:text-white"
      />
      {found && (
        <ul className="my-0.5 max-h-40 overflow-auto rounded border border-gray-300 bg-white text-[0.85em] dark:bg-gray-800 dark:border-gray-600">
          {offered.length === 0 && <li className="px-1.5 py-0.5 text-gray-400">no contact found</li>}
          {offered.map(c => (
            <li key={c.id}>
              <button type="button" onClick={() => addFound(c)}
                className="w-full px-1.5 py-0.5 text-left hover:bg-indigo-50 dark:hover:bg-indigo-500/20 dark:text-white">
                {c.attention}
                {c.company && <span className="ml-2 text-gray-500 dark:text-gray-400">{c.company}</span>}
                <span className="ml-2 text-gray-400">{c.ida || c.id}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-1 min-h-[20px]">
        {entries.map((e, i) => renderChip(e, i, true))}
      </div>
    </div>
  );
};
