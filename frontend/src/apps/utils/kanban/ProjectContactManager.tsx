/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import { useState, useEffect, useCallback, useMemo, ChangeEvent } from "react";
import { getRecords, saveRecord } from "@/api/wcapi";
import { useAuth } from "../../../hooks/useAuth";
import { withDevIdentifier } from '@/components/common/DevIdentifier';

/**
 * ProjectContactManager
 * 
 * A modal component for managing the contact list associated with a project.
 * Contacts are stored in project.refs.links.contact as an array of {id, attention} objects.
 * 
 * Role-based access:
 * - Users with "admin", "manager", or "owner" roles can add/remove contacts
 * - Other users can view but not modify the list
 */

// Authority levels for project access
export type ProjectAuthority = 'read_only' | 'read_write' | 'add_to_comment';

const AUTHORITY_OPTIONS: { value: ProjectAuthority; label: string; desc: string }[] = [
  { value: 'read_only', label: 'View', desc: 'See Gantt & Kanban' },
  { value: 'read_write', label: 'Edit', desc: 'Update actions' },
  { value: 'add_to_comment', label: 'Comment', desc: 'Add comments only' },
];

// Contact as stored in project.refs.links.contact
export interface ProjectContact {
  id: number | string;
  attention?: string;
  authority?: ProjectAuthority;
}

// Full contact record from API
interface ContactRecord {
  id: number | string;
  attention?: string;
  is_active?: boolean;
  role?: string;
  email?: string;
  is_staff?: boolean;
}

interface ProjectContactManagerProps {
  isOpen: boolean;
  onClose: () => void;
  projectId: string;
  projectName: string;
  currentContacts: ProjectContact[];
  onContactsUpdated: (contacts: ProjectContact[]) => void;
}

// Roles that can modify project contacts
const EDITABLE_ROLES = ["admin", "manager", "owner", "Admin", "Manager", "Owner"];

const hasEditPermission = (role: string | undefined): boolean => !!role && EDITABLE_ROLES.includes(role);

export const ProjectContactManager: React.FC<ProjectContactManagerProps> = ({
  isOpen,
  onClose,
  projectId,
  projectName,
  currentContacts,
  onContactsUpdated,
}) => {
  const { user } = useAuth();
  const canEdit = hasEditPermission(user?.role);

  // Local state for contacts being edited
  const [contacts, setContacts] = useState<ProjectContact[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // State for available contacts (for adding new ones)
  const [availableContacts, setAvailableContacts] = useState<ContactRecord[]>([]);
  const [isLoadingAvailable, setIsLoadingAvailable] = useState(false);
  const [availableError, setAvailableError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");

  // Initialize contacts when modal opens
  useEffect(() => {
    if (isOpen) {
      setContacts([...currentContacts]);
      setSaveError(null);
      setSearchQuery("");
    }
  }, [isOpen, currentContacts]);

  // Fetch all available contacts when modal opens
  const fetchAvailableContacts = useCallback(async () => {
    setIsLoadingAvailable(true);
    setAvailableError(null);
    try {
      const response = await getRecords("contact", { is_active: true, limit: 500 });
      const records = response?.results || [];
      const contactList: ContactRecord[] = records
        .filter((r: Record<string, unknown>) => r.id !== undefined && r.id !== null)
        .map((r: Record<string, unknown>) => ({
          id: r.id as number | string,
          attention: typeof r.attention === "string" ? r.attention : undefined,
          is_active: r.is_active === true || r.is_active === "true",
          role: typeof r.role === "string" ? r.role : undefined,
          email: typeof r.email === "string" ? r.email : undefined,
          is_staff: r.is_staff === true || r.is_staff === "true",
        }));
      setAvailableContacts(contactList);
    } catch (error) {
      console.error("Failed to fetch available contacts:", error);
      setAvailableError("Failed to load available contacts");
    } finally {
      setIsLoadingAvailable(false);
    }
  }, []);

  useEffect(() => {
    if (isOpen && canEdit) {
      fetchAvailableContacts();
    }
  }, [isOpen, canEdit, fetchAvailableContacts]);

  // Current contact IDs as a set for quick lookup
  const currentContactIds = useMemo(
    () => new Set(contacts.map((c) => String(c.id))),
    [contacts]
  );

  // Filter available contacts that are not already in the project
  const filteredAvailableContacts = useMemo(() => {
    const filtered = availableContacts.filter(
      (c) => !currentContactIds.has(String(c.id))
    );
    if (!searchQuery.trim()) return filtered;
    const query = searchQuery.toLowerCase();
    return filtered.filter(
      (c) =>
        c.attention?.toLowerCase().includes(query) ||
        c.email?.toLowerCase().includes(query) ||
        String(c.id).includes(query)
    );
  }, [availableContacts, currentContactIds, searchQuery]);

  // Add a contact to the project
  const handleAddContact = (contact: ContactRecord) => {
    if (!canEdit) return;
    setContacts((prev) => [
      ...prev,
      { id: contact.id, attention: contact.attention, authority: 'read_only' as ProjectAuthority },
    ]);
  };

  // Change authority level for a contact
  const handleChangeAuthority = (contactId: number | string, authority: ProjectAuthority) => {
    if (!canEdit) return;
    setContacts((prev) => prev.map((c) =>
      String(c.id) === String(contactId) ? { ...c, authority } : c
    ));
  };

  // Remove a contact from the project
  const handleRemoveContact = (contactId: number | string) => {
    if (!canEdit) return;
    setContacts((prev) => prev.filter((c) => String(c.id) !== String(contactId)));
  };

  // Save changes to the project
  const handleSave = async () => {
    if (!canEdit) return;
    setIsSaving(true);
    setSaveError(null);

    try {
      // Update project.refs.links.contact (with authority). `id` is the project: without it the
      // save is a POST and makes a new project every time.
      const payload = {
        id: Number(projectId),
        refs: {
          links: {
            contact: contacts.map((c) => ({
              id: Number(c.id),
              attention: c.attention || "",
              authority: c.authority || "read_only",
            })),
          },
        },
      };

      await saveRecord("project", payload);
      onContactsUpdated(contacts);
      onClose();
    } catch (error) {
      console.error("Failed to save project contacts:", error);
      const message =
        (error as any)?.response?.data?.message ||
        (error as any)?.message ||
        "Failed to save contacts. Please try again.";
      setSaveError(message);
    } finally {
      setIsSaving(false);
    }
  };

  // Check if there are unsaved changes (ids or authority)
  const hasChanges = useMemo(() => {
    if (contacts.length !== currentContacts.length) return true;
    const currentMap = new Map(currentContacts.map((c) => [String(c.id), c.authority || 'read_only']));
    return contacts.some((c) => {
      const prev = currentMap.get(String(c.id));
      return prev === undefined || prev !== (c.authority || 'read_only');
    });
  }, [contacts, currentContacts]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-[var(--db-overlay)] p-4">
      <div className="relative w-full max-w-2xl rounded-2xl shadow-xl" style={{ background: 'var(--db-surface)' }}>
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4" style={{ borderBottom: '1px solid var(--db-border)' }}>
          <div>
            <h2 className="text-lg font-semibold" style={{ color: 'var(--db-text)' }}>
              Manage Project Contacts
            </h2>
            <p className="mt-1 db-font-sm" style={{ color: 'var(--db-text-muted)' }}>
              {projectName}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 transition"
            style={{ color: 'var(--db-text-dim)' }}
          >
            <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {/* Body */}
        <div className="max-h-[60vh] overflow-y-auto px-6 py-4">
          {saveError && (
            <div className="mb-4 rounded-lg border border-[var(--db-accent-red)] bg-[var(--db-badge-red-bg)] px-4 py-3 db-font-sm text-[var(--db-badge-red-text)]">
              {saveError}
            </div>
          )}

          {/* Current Contacts Section */}
          <div className="mb-6">
            <h3 className="mb-3 db-font-sm font-medium" style={{ color: 'var(--db-text)' }}>
              Current Contacts ({contacts.length})
            </h3>
            {contacts.length === 0 ? (
              <p className="db-font-sm" style={{ color: 'var(--db-text-muted)' }}>
                No contacts assigned to this project.
              </p>
            ) : (
              <div className="space-y-2">
                {contacts.map((contact) => (
                  <div
                    key={contact.id}
                    className="flex items-center justify-between gap-2 rounded-lg px-4 py-2"
                    style={{ border: '1px solid var(--db-border)', background: 'var(--db-surface-alt)' }}
                  >
                    <div className="flex-1 min-w-0">
                      <span className="db-font-sm font-medium" style={{ color: 'var(--db-text)' }}>
                        {contact.attention || `Contact #${contact.id}`}
                      </span>
                      <span className="ml-2 db-font-xs" style={{ color: 'var(--db-text-muted)' }}>
                        #{contact.id}
                      </span>
                    </div>
                    {canEdit ? (
                      <select
                        value={contact.authority || 'read_only'}
                        onChange={(e) => handleChangeAuthority(contact.id, e.target.value as ProjectAuthority)}
                        className="rounded px-2 py-1 db-font-xs db-input"
                      >
                        {AUTHORITY_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </select>
                    ) : (
                      <span className={`rounded-full px-2 py-0.5 db-font-xs font-medium ${
                        contact.authority === 'read_write' ? 'bg-[var(--db-badge-blue-bg)] text-[var(--db-badge-blue-text)]' :
                        contact.authority === 'add_to_comment' ? 'bg-[var(--db-badge-green-bg)] text-[var(--db-badge-green-text)]' :
                        ''
                      }`} style={contact.authority !== 'read_write' && contact.authority !== 'add_to_comment' ? { background: 'var(--db-surface-alt)', color: 'var(--db-text-muted)' } : undefined}>
                        {AUTHORITY_OPTIONS.find(o => o.value === contact.authority)?.label || 'View'}
                      </span>
                    )}
                    {canEdit && (
                      <button
                        type="button"
                        onClick={() => handleRemoveContact(contact.id)}
                        className="rounded p-1 transition hover:bg-[var(--db-badge-red-bg)] hover:text-[var(--db-badge-red-text)]"
                        style={{ color: 'var(--db-text-dim)' }}
                        title="Remove contact"
                      >
                        <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                        </svg>
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Add Contacts Section - Only visible if user can edit */}
          {canEdit && (
            <div>
              <h3 className="mb-3 db-font-sm font-medium" style={{ color: 'var(--db-text)' }}>
                Add Contacts
              </h3>

              {/* Search Input */}
              <div className="mb-3">
                <input
                  type="text"
                  placeholder="Search contacts by name or email..."
                  value={searchQuery}
                  onChange={(e: ChangeEvent<HTMLInputElement>) => setSearchQuery(e.target.value)}
                  className="w-full rounded-lg px-4 py-2 db-font-sm focus:border-[var(--db-accent)] focus:outline-none focus:ring-1 focus:ring-[var(--db-accent)] db-input"
                />
              </div>

              {availableError && (
                <p className="mb-3 db-font-sm text-[var(--db-badge-red-text)]">
                  {availableError}
                </p>
              )}

              {isLoadingAvailable ? (
                <p className="db-font-sm db-text-muted">
                  Loading available contacts...
                </p>
              ) : filteredAvailableContacts.length === 0 ? (
                <p className="db-font-sm db-text-muted">
                  {searchQuery ? "No matching contacts found." : "All contacts are already assigned."}
                </p>
              ) : (
                <div className="max-h-48 space-y-2 overflow-y-auto">
                  {filteredAvailableContacts.slice(0, 50).map((contact) => (
                    <div
                      key={contact.id}
                      className="flex items-center justify-between rounded-lg px-4 py-2"
                      style={{ border: '1px solid var(--db-border)', background: 'var(--db-surface)' }}
                    >
                      <div>
                        <span className="db-font-sm font-medium" style={{ color: 'var(--db-text)' }}>
                          {contact.attention || `Contact #${contact.id}`}
                        </span>
                        {contact.email && (
                          <span className="ml-2 db-font-xs" style={{ color: 'var(--db-text-muted)' }}>
                            {contact.email}
                          </span>
                        )}
                        {contact.role && (
                          <span className="ml-2 rounded-full px-2 py-0.5 db-font-xs" style={{ background: 'var(--db-surface-alt)', color: 'var(--db-text-muted)' }}>
                            {contact.role}
                          </span>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => handleAddContact(contact)}
                        className="rounded p-1 transition hover:bg-[var(--db-badge-green-bg)] hover:text-[var(--db-badge-green-text)]"
                        style={{ color: 'var(--db-text-dim)' }}
                        title="Add contact"
                      >
                        <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
                        </svg>
                      </button>
                    </div>
                  ))}
                  {filteredAvailableContacts.length > 50 && (
                    <p className="text-center db-font-xs" style={{ color: 'var(--db-text-muted)' }}>
                      Showing first 50 results. Use search to narrow down.
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Read-only notice for non-editors */}
          {!canEdit && (
            <div className="rounded-lg border border-[var(--db-accent-gold)] bg-[var(--db-badge-gold-bg)] px-4 py-3 db-font-sm text-[var(--db-badge-gold-text)]">
              <p>
                <strong>View Only:</strong> Your role does not permit editing project contacts.
                Contact an administrator or project manager to make changes.
              </p>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-3 px-6 py-4" style={{ borderTop: '1px solid var(--db-border)' }}>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-4 py-2 db-font-sm font-medium transition"
            style={{ border: '1px solid var(--db-border)', color: 'var(--db-text-muted)' }}
          >
            {canEdit ? "Cancel" : "Close"}
          </button>
          {canEdit && (
            <button
              type="button"
              onClick={handleSave}
              disabled={isSaving || !hasChanges}
              className="rounded-lg bg-[var(--db-btn-primary)] px-4 py-2 db-font-sm font-semibold text-white transition hover:bg-[var(--db-btn-primary-hover)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSaving ? "Saving..." : "Save Changes"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

export default withDevIdentifier(ProjectContactManager, 'ProjectContactManager', 'rose', 'apps/utils/kanban/ProjectContactManager.tsx');