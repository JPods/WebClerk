/* LastChecked: 2026-08-26 | WhereUsed: DynamicDetail, CoreTabPanel, ActionFloatingWindow, TouchForm | WhoCreated: Bill+Claude */
/**
 * ContactPanel — contacts linked to any record via refs.links.contact.
 *
 * Built on DbColumns (PanelTable) for consistent column config, hamburger,
 * section header, collapse, add/remove. Same pattern as every other panel.
 */
import { windowChannel } from '@/utils/windowChannel';
import { usePanelOpen } from "@/hooks/usePanelAdd";
import React, { useCallback, useEffect, useState } from "react";
import { useWindowManager } from "@/context/WindowManagerContext";
import {
  FaEnvelope,
  FaExternalLinkAlt,
  FaPhone,
  FaStar,
  FaTimes,
} from "react-icons/fa";
import { getRecord } from "@/api/wcapi";
import { getModelDetailPath, getModelWindowTitle } from "./getModelDetailPath";
import { DbColumns } from "./DbColumns";
import { madeInWaits } from "./madeInWaits";
import { useDispatch } from "react-redux";
import { showToast } from "@/store/slices/toastSlice";
import { RecordSearchInline } from "./LinkedRecordsPanel";
import type { DbColumnDef } from "./DbColumns";
import { withDevIdentifier } from "@/components/common/DevIdentifier";
import { TouchForm } from "@/pages/admin/TouchForm";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface RefContact {
  contact_id: number;
  purpose: string;
  attention?: string;
  email?: string | { id: any; name: any; value: any }[];
  phone?: string | { id: any; name: any; value: any }[];
  full?: string | string[];
  domain?: string | { id: any; name: any; value: any }[];
  address?: any;
  /** Runtime — resolved display values (fetched from contact record if inline data missing) */
  _resolved_name?: string;
  _resolved_email?: string;
  _resolved_phone?: string;
}

export function normalizeRefsLinksContact(apiContacts: any[]): RefContact[] {
  if (!Array.isArray(apiContacts)) return [];
  return apiContacts.map((c, idx) => {
    let base = c;
    let purpose = c.purpose || '';
    let contact_id: any;
    if (c.contact && typeof c.contact === 'object') {
      base = c.contact;
      purpose = c.purpose || base.purpose || '';
      contact_id = c.contact.id;
    } else {
      contact_id = c.id;
    }
    if (contact_id == null || contact_id === '') contact_id = idx + 1;
    return { contact_id, purpose, attention: base.attention, email: base.email, phone: base.phone, full: base.full || base.address, domain: base.domain, address: base.address };
  });
}

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

interface ContactPanelProps {
  contacts: RefContact[];
  isEditing?: boolean;
  parent_model?: string;
  parentId?: number;
  order_id?: number;
  customer_id?: number;
  customer_name?: string;
  onAdd?: (purpose: string) => void;
  onRemove?: (contactId: number) => void;
  onEdit?: (contact: RefContact) => void;
  onChange?: (contacts: RefContact[]) => void;
  onSaveSuccess?: () => void;
  /** A contact was made here and the door linked it: the list to show, with nothing to save. */
  onMadeHere?: (contacts: RefContact[]) => void;
  /** The parent as the form holds it: + add waits while a document has no party (madeInWaits). */
  parentRecord?: Record<string, any> | null;
  onRefresh?: () => void;
  loading?: boolean;
  allowCreate?: boolean;
  primaryContactId?: number | null;
  onSetPrimary?: (contact: RefContact) => void;
  title?: string;
  defaultCollapsed?: boolean;
}

// Standard purposes in display order
const STANDARD_PURPOSES = [
  "billto", "shipto", "attention", "approver", "buyer",
  "cc", "notify", "support", "rep", "sales",
];

// Purpose badge styles
const PURPOSE_STYLES: Record<string, React.CSSProperties> = {
  billto: { background: 'var(--db-badge-blue-bg)', color: 'var(--db-badge-blue-text)' },
  shipto: { background: 'var(--db-badge-green-bg)', color: 'var(--db-badge-green-text)' },
  attention: { background: 'var(--db-badge-amber-bg)', color: 'var(--db-badge-amber-text)' },
  approver: { background: 'var(--db-badge-purple-bg)', color: 'var(--db-badge-purple-text)' },
  buyer: { background: 'var(--db-badge-cyan-bg)', color: 'var(--db-badge-cyan-text)' },
};

const DEFAULT_PURPOSE_STYLE: React.CSSProperties = {
  background: 'var(--db-surface-alt)',
  color: 'var(--db-text)',
};

const purposeBadgeStyle = (purpose: string): React.CSSProperties =>
  PURPOSE_STYLES[purpose] ?? DEFAULT_PURPOSE_STYLE;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const extractEmail = (field: RefContact["email"]): string => {
  if (!field) return "";
  if (typeof field === "string") return field;
  if (Array.isArray(field) && field.length > 0) {
    const first = field[0];
    return typeof first === "object" ? first.value ?? first.name ?? "" : String(first);
  }
  return "";
};

const extractPhone = (field: RefContact["phone"]): string => {
  if (!field) return "";
  if (typeof field === "string") return field;
  if (Array.isArray(field) && field.length > 0) {
    const first = field[0];
    return typeof first === "object" ? first.value ?? first.name ?? "" : String(first);
  }
  return "";
};

// ---------------------------------------------------------------------------
// Column definitions for DbColumns
// ---------------------------------------------------------------------------

function buildColumns(
  isEditing: boolean,
  primaryContactId: number | null | undefined,
  onSetPrimary: ((contact: RefContact) => void) | undefined,
  onRemove: (contactId: number) => void,
  onOpen: (contact: RefContact) => void,
  onTouch?: (contact: RefContact, channel: 'call' | 'email' | 'text') => void,
): DbColumnDef<RefContact>[] {
  return [
    {
      key: "purpose",
      label: "purpose",
      width: "72px",
      render: (c) => (
        <span
          className="px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wide"
          style={purposeBadgeStyle(c.purpose)}
        >
          {c.purpose || "—"}
        </span>
      ),
    },
    {
      key: "contact_id",
      label: "#",
      width: "48px",
      className: "font-mono text-right",
      render: (c) => <span>#{c.contact_id}</span>,
    },
    {
      key: "name",
      label: "name",
      width: "180px",
      render: (c) => (
        <span className="truncate">
          {c._resolved_name || c.attention || `Contact #${c.contact_id}`}
        </span>
      ),
    },
    {
      key: "email",
      label: "email",
      render: (c) => {
        const email = c._resolved_email || extractEmail(c.email);
        return email ? (
          <span className="truncate flex items-center gap-1" style={{ color: 'var(--db-text-muted)' }}>
            <FaEnvelope size={9} className="shrink-0 cursor-pointer hover:text-blue-400" style={{ color: 'var(--db-text-dim)' }}
              onClick={(e) => { e.stopPropagation(); onTouch?.(c, 'email'); }}
              title="Log email touch"
            />
            <a href={`mailto:${email}`} target="_blank" onClick={(e) => e.stopPropagation()} style={{ color: 'inherit', textDecoration: 'none' }}>{email}</a>
          </span>
        ) : null;
      },
    },
    {
      key: "phone",
      label: "phone",
      width: "130px",
      render: (c) => {
        const phone = c._resolved_phone || extractPhone(c.phone);
        return phone ? (
          <span className="truncate flex items-center gap-1" style={{ color: 'var(--db-text-muted)' }}>
            <FaPhone size={9} className="shrink-0 cursor-pointer hover:text-amber-400" style={{ color: 'var(--db-text-dim)' }}
              onClick={(e) => { e.stopPropagation(); onTouch?.(c, 'call'); }}
              title="Log call touch"
            />
            <a href={`tel:${phone}`} onClick={(e) => e.stopPropagation()} style={{ color: 'inherit', textDecoration: 'none' }}>{phone}</a>
          </span>
        ) : null;
      },
    },
    {
      key: "actions",
      label: "",
      width: "90px",
      render: (c) => (
        <span className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
          {onTouch && (
            <button
              type="button"
              title="Log touch"
              className="p-1 rounded transition-colors db-text-dim hover:text-amber-500"
              onClick={() => onTouch(c, 'call')}
            >
              <FaPhone size={10} />
            </button>
          )}
          {onSetPrimary && (
            <button
              type="button"
              title={primaryContactId === c.contact_id ? "Primary contact" : "Set as primary"}
              className={`p-1 rounded transition-colors ${primaryContactId === c.contact_id ? 'db-text-gold' : 'db-text-dim'}`}
              onClick={() => { if (primaryContactId !== c.contact_id) onSetPrimary(c); }}
              disabled={primaryContactId === c.contact_id}
            >
              <FaStar size={10} />
            </button>
          )}
          {isEditing && (
            <button
              type="button"
              title="Remove contact"
              className="p-1 rounded transition-colors db-text-dim"
              onClick={() => onRemove(c.contact_id)}
            >
              <FaTimes size={10} />
            </button>
          )}
          <button
            type="button"
            title="Open contact"
            className="p-1 rounded transition-colors db-text-dim"
            onClick={() => onOpen(c)}
          >
            <FaExternalLinkAlt size={10} />
          </button>
        </span>
      ),
    },
  ];
}

// ---------------------------------------------------------------------------
// ContactPanel
// ---------------------------------------------------------------------------

const ContactPanel: React.FC<ContactPanelProps> = ({
  contacts = [],
  isEditing = false,
  parent_model,
  parentId,
  onRemove,
  onChange,
  onSaveSuccess,
  onMadeHere,
  parentRecord,
  primaryContactId,
  onSetPrimary,
  title = "Contacts",
  defaultCollapsed = false,
}) => {
  const windowManager = useWindowManager();
  const dispatch = useDispatch();
  const [resolvedContacts, setResolvedContacts] = useState<RefContact[]>([]);

  // Resolve missing contact data from backend
  useEffect(() => {
    let cancelled = false;
    const resolve = async () => {
      const resolved = await Promise.all(
        contacts.map(async (c) => {
          const inlineEmail = extractEmail(c.email);
          const inlinePhone = extractPhone(c.phone);
          const hasName = c.attention && c.attention !== `Contact #${c.contact_id}`;
          if ((inlineEmail || inlinePhone) && hasName) {
            return { ...c, _resolved_name: c.attention, _resolved_email: inlineEmail, _resolved_phone: inlinePhone };
          }
          if (!c.contact_id || c.contact_id <= 0) return c;
          try {
            const result = await getRecord("contact", c.contact_id);
            const data = result?.record ?? result;
            const comms = data?.communications;
            return {
              ...c,
              _resolved_name: c.attention || data?.attention || data?.name || [data?.name_first, data?.name_last].filter(Boolean).join(" ") || undefined,
              _resolved_email: inlineEmail || comms?.emails?.[0]?.email || "",
              _resolved_phone: inlinePhone || comms?.phones?.[0]?.number || "",
            };
          } catch {
            return c;
          }
        })
      );
      if (!cancelled) setResolvedContacts(resolved);
    };
    resolve();
    return () => { cancelled = true; };
  }, [contacts]);

  // Sort: standard purposes first, then alphabetical
  const sorted = [...resolvedContacts].sort((a, b) => {
    const idxA = STANDARD_PURPOSES.indexOf(a.purpose);
    const idxB = STANDARD_PURPOSES.indexOf(b.purpose);
    const orderA = idxA >= 0 ? idxA : STANDARD_PURPOSES.length;
    const orderB = idxB >= 0 ? idxB : STANDARD_PURPOSES.length;
    if (orderA !== orderB) return orderA - orderB;
    return (a.purpose || "").localeCompare(b.purpose || "");
  });

  // A contact saved anywhere may be one of these: the parent rereads its links.
  useEffect(() => windowChannel.on('record-saved', ({ model }) => {
    if (model === 'contact') onSaveSuccess?.();
  }), [onSaveSuccess]);

  const handleOpen = (contact: RefContact) => {
    const path = getModelDetailPath("contact", contact.contact_id);
    const label = getModelWindowTitle("contact", contact.contact_id, undefined, contact.attention);
    windowManager.ensureWindow(path, label, { maximized: false });
  };

  const handleRemove = (contactId: number) => {
    if (onChange) onChange(contacts.filter((c) => c.contact_id !== contactId));
    if (onRemove) onRemove(contactId);
  };

  const [adding, setAdding] = useState(false);
  const existingIds = new Set(contacts.map(c => Number(c.contact_id)));

  const handleSelectContact = (record: any) => {
    if (onChange) {
      const newContact: RefContact = {
        contact_id: record.id,
        purpose: "primary",
        attention: record.attention || record.name || [record.name_first, record.name_last].filter(Boolean).join(" ") || undefined,
        email: record.email || record.communications?.emails?.[0]?.email,
        phone: record.phone || record.communications?.phones?.[0]?.number,
      };
      onChange([...contacts, newContact]);
    }
    setAdding(false);
  };

  const contactPanelKey = `${parent_model}:${parentId}:contact`;

  // Dismiss search when another panel opens its assign
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (detail?.panelKey && detail.panelKey !== contactPanelKey) setAdding(false);
    };
    window.addEventListener('panel-assign-opened', handler);
    return () => window.removeEventListener('panel-assign-opened', handler);
  }, [contactPanelKey]);

  const [touchContact, setTouchContact] = useState<RefContact | null>(null);
  const [touchChannel, setTouchChannel] = useState<string>('call');

  const handleAssign = () => {
    window.dispatchEvent(new CustomEvent('panel-assign-opened', { detail: { panelKey: contactPanelKey } }));
    setAdding(true);
  };

  // + add (Bill, 2026-12-08): the panel says only where it is. The door lists the contact and the
  // parent in each other's refs.links and gives the contact the parent's customer or vendor
  // (core/services/new.py _born_in). A parent not yet saved has no id to be made in, so it
  // offers no + add ("Front end should refuse making related records for a non-existing
  // primary source record").
  const handleAddNew = useCallback(async () => {
    if (!parent_model || !parentId) return;
    try {
      const { newRecord } = await import('@/api/wcapi');
      const made = await newRecord('contact', { _parent: { model: parent_model, id: parentId } });
      const created: any = { ...(made.record || {}), id: made.id };
      onMadeHere?.([...contacts, {
        contact_id: created.id,
        purpose: 'primary',
        attention: created.attention || created.name || `#${created.id}`,
        email: created.email || '',
        phone: '',
      }]);
      windowManager.ensureWindow(getModelDetailPath('contact', created.id),
        getModelWindowTitle('contact', created.id, created.ida), { width: 500, height: 500 });
    } catch (err: any) {
      dispatch(showToast({ message: `Could not add contact: ${err?.response?.data?.message || err?.message || err}`, type: 'error' }));
    }
  }, [contacts, onMadeHere, parent_model, parentId, windowManager, dispatch]);

  const handleTouch = useCallback((contact: RefContact, channel: 'call' | 'email' | 'text') => {
    setTouchChannel(channel);
    setTouchContact(contact);
  }, []);

  const opener = usePanelOpen('contact');
  const columns = buildColumns(isEditing, primaryContactId, onSetPrimary, handleRemove, handleOpen, handleTouch);

  return (
    <>
      <DbColumns<RefContact>
        storageKey={`panel:${parent_model || 'generic'}:contacts`}
        columns={columns}
        data={sorted}
        rowKey={(c) => `${c.contact_id}-${c.purpose}`}
        onOpenRow={(c, el) => opener.open(c.contact_id, c.attention || `#${c.contact_id}`, el)}
        onOpenWindow={(c) => opener.openWindow(c.contact_id)}
        onMoveRow={(c, el) => opener.move(c.contact_id, c.attention || `#${c.contact_id}`, el)}
        openKey={opener.openId == null ? null : sorted.find((c) => c.contact_id === opener.openId)
          ? `${opener.openId}-${sorted.find((c) => c.contact_id === opener.openId)!.purpose}` : null}
        sectionLabel={title}
        sectionIcon="👤"
        onAdd={isEditing && parentId ? handleAddNew : undefined}
        addWaits={madeInWaits(parent_model || '', parentRecord)}
        onAssign={isEditing ? handleAssign : undefined}
        defaultCollapsed={defaultCollapsed}
        compact
        emptyMessage="No contacts linked"
      />
      {opener.recordCard}
      {adding && (
        <RecordSearchInline linkedModel="contact" excludeIds={existingIds}
          onSelect={handleSelectContact} onClose={() => setAdding(false)} />
      )}
      {touchContact && (
        <TouchForm
          mode="inline"
          ctx={{
            model: parent_model || '',
            recordId: parentId || 0,
            contactId: touchContact.contact_id,
            contactName: touchContact._resolved_name || touchContact.attention || '',
            contactPhone: touchContact._resolved_phone || extractPhone(touchContact.phone) || '',
            contactEmail: touchContact._resolved_email || extractEmail(touchContact.email) || '',
            orgId: 0,
            orgModel: '',
            defaultSubject: '',
            defaultChannel: touchChannel as any,
          }}
          onClose={() => setTouchContact(null)}
          onSaved={() => { /* stay open — user closes manually after send */ }}
        />
      )}
    </>
  );
};

const ContactPanelWrapped = withDevIdentifier(ContactPanel, "ContactPanel", "teal", 'apps/common/components/panels/ContactPanel.tsx');
export { ContactPanelWrapped as ContactPanel };
export default ContactPanelWrapped;
