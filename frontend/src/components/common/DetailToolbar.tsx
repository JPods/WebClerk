/* LastChecked: 2026-08-06 | WhereUsed: All ui.json detail pages, all Display pages | WhoCreated: Claude */
/**
 * DetailToolbar — universal action bar for any record detail page.
 *
 * Print templates come from Report records (target_model + output_type='print').
 * Report.config.layout holds a PrintLayout JSON that UniversalPrint renders.
 */
import { useModelBehaviors } from '@/hooks/useModelBehaviors';
import { labelOfValue, selectOptionsOf } from '@/utils/fieldBehaviorsOf';
import { useFormatting } from '@/context/FormattingContext';
import React, { useEffect, useState } from 'react';
import { useDispatch } from 'react-redux';
import { showToast } from '@/store/slices/toastSlice';
import { openUniversalPrint } from '@/components/print/UniversalPrint';
import type { PrintLayout } from '@/components/print/printLayoutTypes';
import { openPrintWindow } from '@/apps/transactions/components/detail/TransactionPrint';
import PrintReportDropdown from './PrintReportDropdown';
import type { ReportRecord } from './PrintReportDropdown';
import ToolbarIcon from './ToolbarIcon';
import { TB } from './toolbarActions';
import { WorkflowSelect } from './WorkflowSelect';
import { manageAction } from '@/api/wcapi';
import { actsOnSelection, runOnSelection } from '@/pages/admin/reportOnSelection';
import { downloadText } from '@/utils/downloadText';
import { safeHref } from '@/utils/safeHref';
import { DollarSign } from 'lucide-react';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface DetailToolbarProps {
  data?: any;
  currentData?: any;
  modelName: string;
  layout?: any;
  mode?: 'add' | 'edit' | 'view';
  isEditing?: boolean;
  canEdit?: boolean;
  /** The server's may_edit for this record, whatever its state: what the workflow list goes by. */
  mayEdit?: boolean;
  saving?: boolean;
  /** Why Save is off: the edit would break a size limit. Shown beside the button. */
  saveBlocked?: string;
  canDelete?: boolean;
  companyInfo?: any;
  logos?: any;
  documentText?: any;
  designMode?: boolean;
  userRole?: string;
  /** Opens a record that may be edited (canEdit) and is not being edited. */
  onEdit?: () => void;
  onAddNew?: () => void;
  onSave?: () => void;
  onCancel?: () => void;
  onClose?: () => void;
  onDelete?: () => void;
  onToggleDesign?: () => void;
  onWorkflowComplete?: (result?: any) => void;
  /** A workflow command that must follow a save (a receipt's spread) saves through this; true when taken. */
  onWorkflowSaveFirst?: () => Promise<boolean>;
  /** Reloads the record after a workflow command that rewrote it. */
  onWorkflowRefresh?: () => void;
  /** Add Cash (order) — creates a new cash record */
  onAddCash?: () => void;
  /** Apply Cash (invoice) — applies existing cash to this invoice */
  onApplyCash?: () => void;
  className?: string;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const DetailToolbar: React.FC<DetailToolbarProps> = ({
  data, currentData, modelName, layout,
  mode: modeProp, isEditing: isEditingProp,
  canEdit = true, mayEdit, saving = false, saveBlocked, canDelete = true,
  companyInfo, logos, documentText,
  onEdit, onAddNew, onSave, onCancel, onClose, onDelete,
  onWorkflowComplete, onWorkflowSaveFirst, onWorkflowRefresh,
  onAddCash, onApplyCash,
  className = '',
}) => {
  const dispatch = useDispatch();
  const formatting = useFormatting();
  const behaviors = useModelBehaviors(modelName);
  const isEditing = modeProp ? modeProp !== 'view' : (isEditingProp ?? false);
  const [deleteConfirm, setDeleteConfirm] = useState(false);
  // Holding ⌘ (Ctrl on Windows) turns Cancel into Delete (Bill, 2026-12-11: "My expectation
  // was command-key-down would switch cancel button to delete"). The click still asks once.
  const [commandHeld, setCommandHeld] = useState(false);
  const [confirmAtCancel, setConfirmAtCancel] = useState(false);
  useEffect(() => {
    const held = (e: KeyboardEvent) => setCommandHeld(e.metaKey || e.ctrlKey);
    const released = () => setCommandHeld(false);
    window.addEventListener('keydown', held);
    window.addEventListener('keyup', held);
    window.addEventListener('blur', released);
    return () => {
      window.removeEventListener('keydown', held);
      window.removeEventListener('keyup', held);
      window.removeEventListener('blur', released);
    };
  }, []);
  const mayDelete = !!(canDelete && onDelete && canEdit && data?.id);

  const handlePrintSelect = async (report: ReportRecord) => {
    const rec = currentData || data;
    if (!rec?.id) return;

    const config = report.config || {};

    // URL-type report — opens a page
    if (config.action === 'open_url' && config.url) {
      const url = safeHref(config.url);
      if (url) window.open(url, '_blank');
      else dispatch(showToast({ message: `${report.name} names an address that is not a web page: ${config.url}`, type: 'error' }));
      return;
    }

    // Action-type report — calls a manage action
    if (config.action) {
      const confirmMsg = config.confirm as string;

      // A report that acts on a selection: this record is the selection, run as a list runs it.
      if (actsOnSelection(config.action)) {
        const said = await runOnSelection(report, modelName, [Number(rec.id)], confirmMsg);
        if (!said) return;
        dispatch(showToast({ message: said.message, type: said.type }));
        if (said.ran) {
          onWorkflowComplete?.(said);
          if (!isEditing) onWorkflowRefresh?.();    // what the action wrote on the record, such as that it was emailed
        }
        return;
      }
      if (confirmMsg && !confirm(confirmMsg)) return;

      // Build params from record fields
      const paramsMap = (config.params_from_record || {}) as Record<string, string>;
      const params: Record<string, unknown> = {};
      for (const [paramKey, recordField] of Object.entries(paramsMap)) {
        params[paramKey] = rec[recordField as string];
      }
      // Merge any static params
      if (config.params) Object.assign(params, config.params);

      try {
        const result = await manageAction(config.action as string, params);
        const resData = result?.data?.data ?? result?.data ?? result;

        // Download-type action — result contains file content
        if (config.download && resData && !resData.error) {
          const content = resData[config.download_field as string || 'vcard'] || resData.content || '';
          const filename = resData.filename || `${report.name || 'export'}.${config.download_ext || 'txt'}`;
          const mime = (config.download_mime as string) || 'text/vcard';
          downloadText(content, filename, mime);
          dispatch(showToast({ message: `Downloaded ${filename}`, type: 'success' }));
        } else {
          const msg = resData?.error
            ? `Error: ${resData.error}`
            : resData?.message || `${report.name}: done`;
          dispatch(showToast({ message: msg, type: resData?.error || resData?.refused?.length ? 'error' : 'success' }));
        }
        onWorkflowComplete?.(resData);
        if (!isEditing) onWorkflowRefresh?.();      // what the action wrote on the record, such as that it was emailed
      } catch (e: any) {
        dispatch(showToast({ message: `${report.name} failed: ${e.message || e}`, type: 'error' }));
      }
      return;
    }

    const notPrinted = (e: any) =>
      dispatch(showToast({ message: `${report.name} did not print: ${e?.response?.data?.message || e.message}`, type: 'error' }));
    const printForm = config.form;
    if (printForm) {
      // Report has a form.json — use UniversalPrint
      openUniversalPrint(rec, companyInfo, printForm as PrintLayout,
        { formatting, reportConfig: config, report: { id: report.id, name: report.name } }).catch(notPrinted);
    } else if (layout) {
      // Fallback to detail-layout-based HTML print
      openPrintWindow(rec, companyInfo, logos, documentText, modelName, layout, formatting).catch(notPrinted);
    } else {
      dispatch(showToast({ message: `${report.name || 'Report'}: no layout configured`, type: 'info' }));
    }
  };

  return (
    <div className={`flex items-center gap-1 px-2 py-1 no-print ${className}`}
      style={{ minHeight: 60, background: 'var(--db-surface, #fff)', borderBottom: '1px solid var(--db-border, #dee2e6)', color: 'var(--db-text, #212529)' }}>

      {onAddNew && (
        <ToolbarIcon action={TB.addRecord} title="Add New Record" onClick={onAddNew} />
      )}

      {onEdit && canEdit && !isEditing && data?.id && (
        <ToolbarIcon action={TB.edit} title="Edit this record" onClick={onEdit} />
      )}
      <ToolbarIcon action={TB.save} title={saving ? 'Saving...' : (saveBlocked || 'Save')} disabled={!isEditing || saving || !!saveBlocked} onClick={onSave} />
      <ToolbarIcon action={TB.discard} title="Discard" disabled={!isEditing} onClick={onCancel} />
      {isEditing && saveBlocked && (
        <span data-wc="save-blocked" className="text-xs text-red-600 dark:text-red-400 max-w-md leading-tight">{saveBlocked}</span>
      )}
      {onClose && (confirmAtCancel && mayDelete ? (
        <button data-wc="delete-confirm"
          className="px-2 py-0.5 db-font-sm font-semibold rounded bg-red-600 text-white hover:bg-red-700 transition-colors"
          onClick={() => { setConfirmAtCancel(false); onDelete!(); }}
          onBlur={() => setConfirmAtCancel(false)}
          autoFocus
          title="Click again to confirm delete"
        >
          Confirm?
        </button>
      ) : commandHeld && mayDelete ? (
        <ToolbarIcon action={TB.deleteRecord} title="Delete Record (release ⌘ for Cancel)" danger
          onClick={() => setConfirmAtCancel(true)} />
      ) : (
        <ToolbarIcon action={TB.cancel} title="Cancel / Close Record (hold ⌘ to delete)" onClick={onClose} />
      ))}

      {/* Report / Print — reads Report records */}
      <PrintReportDropdown
        modelKey={modelName}
        disabled={!data?.id}
        onSelect={handlePrintSelect}
      />

      <WorkflowSelect modelName={modelName} record={data} onComplete={onWorkflowComplete || (() => {})}
        onSaveFirst={onWorkflowSaveFirst} onRefresh={onWorkflowRefresh} mayEdit={mayEdit} />

      {/* Cash buttons */}
      {onAddCash && data?.id && (
        <button
          onClick={onAddCash}
          className="flex items-center gap-1 px-2 py-1 db-font-sm font-medium rounded transition-colors"
          style={{ background: 'color-mix(in srgb, var(--db-accent-green) 12%, transparent)', color: 'var(--db-accent-green)', border: '1px solid color-mix(in srgb, var(--db-accent-green) 30%, transparent)' }}
          title="Enter a single installment"
        >
          <DollarSign size={16} strokeWidth={2.5} />
          Enter Cash
        </button>
      )}
      {onApplyCash && data?.id && (
        <button
          onClick={onApplyCash}
          className="flex items-center gap-1 px-2 py-1 db-font-sm font-medium rounded transition-colors"
          style={{ background: 'color-mix(in srgb, var(--db-accent-green) 12%, transparent)', color: 'var(--db-accent-green)', border: '1px solid color-mix(in srgb, var(--db-accent-green) 30%, transparent)' }}
          title="Apply cash to invoices"
        >
          <DollarSign size={16} strokeWidth={2.5} />
          Apply Cash
        </button>
      )}

      {/* Status + total + balance badges */}
      <span className="flex-1" />
      {data?.status && (
        <span className="db-font-xs px-1.5 py-0.5 rounded-full font-medium"
          style={data.status === 'open' || data.status === 'active'
            ? { background: 'color-mix(in srgb, var(--db-accent) 15%, transparent)', color: 'var(--db-accent)' }
            : { background: 'var(--db-surface-alt)', color: 'var(--db-text-muted)' }
          }>{labelOfValue(selectOptionsOf(behaviors.status), data.status)}</span>
      )}
      {/* Totals follow the edit: currentData carries the server's totals_preview while editing. */}
      {(currentData || data)?.totals?.total != null && (
        <span className="db-font-sm" style={{ color: 'var(--db-text-muted)' }}>total: <span className="font-medium">${((currentData || data).totals.total ?? 0).toLocaleString()}</span></span>
      )}
      {((currentData || data)?.totals?.balance ?? 0) > 0 && (
        <span className="db-font-sm" style={{ color: 'var(--db-accent-red)' }}>bal: <span className="font-medium">${((currentData || data).totals?.balance ?? 0).toLocaleString()}</span></span>
      )}
      {data?.id && <span className="db-font-sm font-mono" style={{ color: 'var(--db-text-dim)' }}>#{data.id}</span>}

      {/* Delete — far right, single confirm */}
      {canDelete && onDelete && (
        deleteConfirm ? (
          <button
            className="ml-2 px-2 py-0.5 db-font-sm font-semibold rounded bg-red-600 text-white hover:bg-red-700 transition-colors"
            onClick={() => { setDeleteConfirm(false); onDelete(); }}
            onBlur={() => setDeleteConfirm(false)}
            autoFocus
            title="Click again to confirm delete"
          >
            Confirm?
          </button>
        ) : (
          <ToolbarIcon action={TB.deleteRecord} title="Delete Record" danger
            disabled={!canEdit || !data?.id}
            onClick={() => setDeleteConfirm(true)} />
        )
      )}
    </div>
  );
};

export default DetailToolbar;
export { DetailToolbar };
