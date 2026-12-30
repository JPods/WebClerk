/* LastChecked: 2026-09-09 | WhereUsed: TransactionDetail, OrgDetail | WhoCreated: Claude */
/**
 * PanelSectionRenderer — renders a single collapsible panel section.
 *
 * Link-type panels (contacts, documents, touches, actions) use LinkedRecordsPanel
 * for the standard db.columns header with hamburger (≡), count, and assign button.
 * Comments stays as CommentsPanel. Other types fall back to CollapsiblePanel + panelRegistry.
 *
 * Times and billing panels show summary + controls in the header (always visible when collapsed).
 */
import React from 'react';
import type { PanelSection } from '@/hooks/useDetailLayout';
import CollapsiblePanel from '@/apps/common/components/CollapsiblePanel';
import { LinkedRecordsPanel } from '@/apps/common/components/panels/LinkedRecordsPanel';
import { renderPanel } from '@/components/common/panelRegistry';
import { useWindowManager } from '@/context/WindowManagerContext';
import { ActionTimeHeader } from '@/components/clock/ActionTime';

/** Panels that should render as LinkedRecordsPanel with db.columns header */
const LINKED_PANEL_MODELS = new Set([
  'contacts', 'documents', 'touches', 'actions',
  'phone', 'email', 'domain', 'address',  // contact comms
]);

/** Map panel content name to the linked model name */
const PANEL_TO_MODEL: Record<string, string> = {
  contacts: 'contact',
  documents: 'document',
  touches: 'touch',
  actions: 'action',
};

interface PanelSectionRendererProps {
  section: PanelSection;
  data: any;
  isEditing: boolean;
  /** The form holds unsaved edits (a panel whose command needs the saved record asks). */
  hasChanges?: boolean;
  modelName: string;
  onChange: (field: string, value: unknown) => void;
  onRefresh: () => void;
  loggedInUserName?: string;
}

const PanelSectionRenderer: React.FC<PanelSectionRendererProps> = ({
  section, data, isEditing, hasChanges, modelName, onChange, onRefresh,
}) => {
  const windowManager = useWindowManager();

  // Link-type panels → LinkedRecordsPanel (db.columns header with hamburger + assign)
  if (LINKED_PANEL_MODELS.has(section.content) && data?.id) {
    const linkedModel = PANEL_TO_MODEL[section.content] || section.content;
    return (
      <LinkedRecordsPanel
        linkedModel={linkedModel}
        parentModel={modelName}
        parentId={data.id}
        defaultCollapsed={section.collapsed ?? true}
        collapseWhenEmpty={section.collapse_when_empty ?? false}
      />
    );
  }

  // An action's time: its header carries the total, the clock and whether the time is billable.
  const headerActions = section.content === 'billing' && data?.id
    ? <ActionTimeHeader actionId={Number(data.id)} billable={data.config?.billable}
        onBillable={(next) => onChange('config.billable', next)} />
    : undefined;

  // Build panel context for panelRegistry
  const panelCtx = {
    modelName,
    recordId: data?.id ?? 0,
    data,
    isEditing,
    hasChanges,
    onFieldChange: onChange,
    onRefresh,
    ensureWindow: (path: string, title: string) => windowManager.ensureWindow(path, title),
    sectionConfig: section.config,
  };

  // Everything else (comments, times, billable, financials, etc.) → CollapsiblePanel + panelRegistry
  return (
    <CollapsiblePanel
      label={section.label}
      storageKey={`panel_${modelName}_${section.content}`}
      defaultCollapsed={section.collapse_when_empty ? true : (section.collapsed ?? false)}
      headerActions={headerActions}
    >
      {renderPanel(section.content, panelCtx)}
    </CollapsiblePanel>
  );
};

export default PanelSectionRenderer;
