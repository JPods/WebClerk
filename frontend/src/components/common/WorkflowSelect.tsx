/**
 * WorkflowSelect — dropdown in the detail toolbar for workflow operations.
 *
 * Replaces the bottom ManageActionPanel. Shows available wcapi/manage
 * actions as a select list. Selecting an action executes it (with confirm
 * if needed).
 */
import React, { useCallback, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { showToast } from '@/store/slices/toastSlice';
import { refusedFrom } from '@/api/wcapi';
import { useNavigate } from 'react-router-dom';
import { usePermissions } from '@/context/PermissionsContext';
import { PageRoutes } from '@/routes/Routes';
import { requestReset } from '@/api/auth';
import { delinkLabel } from '@/utils/delinkLabel';
import { isAccountingLogin, isAdminLogin, isOperationsLogin, type Login } from '@/utils/adminLogin';
import OrderOpenLinesDialog, { OrderCompleteReport, type CompleteReport, type OpenLines } from './OrderOpenLinesDialog';
import SerialIssueDialog from './SerialIssueDialog';
import ProductionNoteDialog from './ProductionNoteDialog';
import InvoiceTimeDialog from './InvoiceTimeDialog';
import ConnectionKeysDialog from './ConnectionKeysDialog';
import { JournalEntryDialog, RefundDialog, ReverseEntryDialog, SettleChargeDialog, SettleRefundDialog, UnapplyDialog } from './LedgerDialogs';

interface ActionDef {
  key: string;
  label: string;
  icon?: string;
  confirm?: string;
  params?: (record: any) => Record<string, unknown>;
  /** A command on this record: POST /wcapi/<model>/<id>/<command>/ with params as the body. */
  command?: string;
  /** A read-only command whose answer may hold a ``warning`` to confirm first. No warning, or no answer: it goes on. */
  warns?: string;
  /** The command rewrites this record: reload it afterwards. */
  reload?: boolean;
  /** Shown only when this holds for the record and the person signed in. */
  when?: (record: any, user?: Login | null) => boolean;
  /** What the server asks of the role beside this record: the kind of record the command makes or
   *  writes. Not offered to a role that may not (a rep makes no invoice; Bill, 2026-12-26, Q742). */
  needs?: [model: string, right: 'create' | 'edit'];
  /** It changes this record, so it is offered only where this person may change it (may_edit): a
   *  rep's order that has an invoice is with operations (Q743). */
  edits?: boolean;
  /** A dialog gathers the command's body first. */
  dialog?: 'serial_issue' | 'production_note' | 'invoice_time' | 'connection_keys' | 'unapply' | 'refund' | 'settle_refund' | 'settle_charge' | 'journal_entry' | 'reverse_entry';
  /** One value the person types first, sent as params[field]; Cancel or nothing typed runs nothing. */
  ask?: { field: string; words: string };
  /** A yes or no the person answers first, sent as params[field] true or false. Asked only when `when` holds for
   *  the record; when it does not, false is sent and nothing is asked. */
  yesNo?: { field: string; words: string; when: (record: any) => boolean };
  /** What the toast says the command did, from its result; `<label> completed` when absent. */
  done?: (result: any) => string;
  /** The command was taken and what it tells is no success (a refund the card processor declined). */
  isWarning?: (result: any) => boolean;
  /** Opens a screen for this record instead of running anything. */
  opens?: (record: any) => string;
  /** The command runs on another record (a claim Action's serial); null hides the entry. */
  on?: (record: any) => { model: string; id: number } | null;
}

/** The serial a claim or service Action is for (refs.links.serial, the standard shape). */
export const serialOf = (r: any): { model: string; id: number } | null => {
  const id = r?.refs?.links?.serial?.[0]?.id;
  return ['warranty-claim', 'serial-service'].includes(r?.purpose) && id ? { model: 'serial', id: Number(id) } : null;
};

/** A receipt's charges left over after its lines' landed shares (totals.unallocated): the
 *  journalize refusal unallocated_charges names them, and the person ticks to post them anyway. */
interface UnallocatedAsk { action: ActionDef; unallocated: Record<string, number> }

/** contact~delink (Bill, 2026-12-09: "users should have to be in to contact record and execute
 *  a verb that has a confirm warning"). One entry per org the contact is linked to. */
const delinkFrom = (role: string): ActionDef => ({
  key: `delink_${role}`, label: delinkLabel(role), command: 'delink', reload: true,
  when: (r) => !!(r?.[role] ?? r?.[`${role}_id`]),
  confirm: `Take this contact off its ${role}? The contact stays, but it no longer appears on the ${role} `
    + `and what is made for it no longer takes that ${role}. This is not undone here: to put it back, assign `
    + `the contact on the ${role} again.`,
  params: () => ({ model: role }),
});

/** A correction the nightly cleanup proposed and nobody has decided (Bill, 2026-12-25, Q640). */
const isOpenCorrection = (r: any): boolean => r?.category === 'correction' && r?.status === 'proposed';

/** contact~invite and contact~uninvite (Bill, 2026-12-25, Q649: a person's first login is an
 *  admin's invitation). Offered to an admin on a contact that has an email; the server decides
 *  who may, and refuses with the reason (a contact with a password, no role that signs in). */
export const inviteOffered = (r: any, user?: Login | null): boolean =>
  !!r?.email && isAdminLogin(user);
const invitation: ActionDef[] = [
  { key: 'invite', label: 'Invite to sign in', command: 'invite', reload: true, when: inviteOffered,
    confirm: 'Send this contact a one-time link to choose a password? They then sign in with the role on this '
      + 'record. If they were invited before and have not used the link, this sends a new one and the '
      + 'earlier link stops working.',
    params: () => ({}) },
  { key: 'uninvite', label: 'Withdraw invitation', command: 'uninvite', reload: true, when: inviteOffered,
    confirm: 'Withdraw the invitation? The link sent to this contact stops working.',
    params: () => ({}) },
];

/** Who publishes an item, as the server holds it (access.PUBLISH_ROLES): production, an admin, a superuser. */
export const isPublisherLogin = (user?: Login | null): boolean => isAdminLogin(user) || user?.role === 'production';

/** item~publish answers that an item was published already; it is said as that, not as a success of its own. */
export const publishDone = (result: any): string => (result?.already_published ? 'Already published' : 'Published');

/** Commands of the accounting roles (Bill, 2026-12-28, Q787-Q789). */
const ofAccounting = (_r: any, user?: Login | null): boolean => isAccountingLogin(user);

/** Lock and Unlock a document by hand (transactions/services/document_lock.py: quote, order, invoice, purchase,
 *  receipt). The server's refusals say "unlock it first", and no screen offered either (walk-through J5, 2026-12-29).
 *  Lock: whoever may change the document, as the server gates it. Unlock: an admin or superuser. Each asks why;
 *  the server requires the reason and keeps it on the record. */
const lockAndUnlock = (model: string): ActionDef[] => [
  { key: 'lock', label: 'Lock', command: 'lock', reload: true, needs: [model, 'edit'], edits: true,
    when: (r) => r?.status !== 'locked',
    ask: { field: 'reason', words: `Why is this ${model} locked? While it is locked only comments and payments go through, `
      + 'until an admin or superuser unlocks it.' },
    done: () => 'Locked' },
  { key: 'unlock', label: 'Unlock', command: 'unlock', reload: true,
    when: (r, user) => r?.status === 'locked' && isAdminLogin(user),
    ask: { field: 'reason', words: `Why is this ${model} unlocked? It goes back to the status it had before it was locked.` },
    done: () => 'Unlocked' },
];

/** Unjournalize (transactions/services/journal_commands.py: invoice, cash, purchase, receipt, workorder): the way
 *  out the refusals of a journalized document name, for accounting and an admin, with a reason the server requires
 *  and counts. Offered only on a journalized record. */
const unjournalize = (model: string): ActionDef => ({
  key: 'unjournalize', label: 'Unjournalize', command: 'unjournalize', reload: true,
  when: (r, user) => !!r?.dt_journaled && isAccountingLogin(user),
  ask: { field: 'reason', words: `Why must this ${model} be unjournalized? Its journal entries are reversed, nothing is erased, `
    + 'and the reason is kept on the record. The usual way to correct a journalized record is an amending document.' },
  done: (result) => `Unjournalized: ${result?.reversed ?? 0} journal rows reversed`,
});

/** A document has comments a copy could carry: any channel, of the document or of one of its lines (Bill, Q898),
 *  with an entry a person or a command wrote. The line that says the document was emailed is never copied
 *  (record_clone), so it alone is nothing to ask about. */
const said = (comments: unknown): boolean => !!comments && typeof comments === 'object'
  && Object.values(comments as Record<string, unknown>).some((entries) => Array.isArray(entries)
    && entries.some((entry: { source?: unknown } | null) => entry?.source !== 'email'));
export const hasComments = (r: { comments?: unknown; lines?: unknown } | null | undefined): boolean =>
  said(r?.comments) || (Array.isArray(r?.lines) && r.lines.some((line: { comments?: unknown } | null) => said(line?.comments)));

/** A credit memo is an invoice whose total is below zero (the server's test: commission_compute.is_credit_memo). */
export const isCreditMemo = (r: { totals?: { total?: unknown } } | null | undefined): boolean => Number(r?.totals?.total) < 0;

/** Workflow, Clone on a document (Bill, 2026-12-30, Q885 and Q891): the person is told what the copy's lines will
 *  be and asked whether the comments go along; the server does as answered, the same for every role. The copy's
 *  header is a new document's for that customer (Bill, 2026-12-30: "in other respects is the sames as manually
 *  entering the lines in a new transaction record"). */
const cloneOf = (model: string): Pick<ActionDef, 'command' | 'confirm' | 'yesNo' | 'done' | 'params'> => ({
  command: 'clone',
  confirm: `Copy this ${model}? The copy is a new ${model} at status planned, for the same customer. Its lines are set `
    + "at today's costs and prices, and each line's discount is kept. Everything else is as on a new "
    + `${model} for this customer today: its terms, price level, tax, addresses, contact and dates are not this one's.`,
  yesNo: { field: 'include_comments', when: hasComments,
    words: `Copy the comments of this ${model} and of its lines to the new one as well?\n\nOK: the comments are copied.\nCancel: the copy is made without them.` },
  done: cloneDone,
  params: () => ({ include_children: true }),
});

/** What Clone tells: the copy by its number, which the form then opens (madeDocument), and whether its comments
 *  came along. What the server says of the lines (today's costs and prices, discounts kept) follows from its messages. */
export function cloneDone(r: any): string {
  const copy = `${r?.model_name ?? 'record'} ${r?.clone_ida || `#${r?.clone_id}`}`;
  const count = Number(r?.comments_cloned) || 0;
  return `Copied: this is the copy, ${copy}` + (count ? `, with the ${count === 1 ? 'comment' : `${count} comments`}` : '');
}

/** quote|order|invoice~populate_commission (commission_compute.populate_commission): sets each line's commission from
 *  the rep the document names in rep_id, or its customer's. The server's refusals and the comm% column name it, and
 *  no screen offered it (walk-through defect 22, 2026-12-30). Accounting and an admin, as the server gates it as
 *  shipped (Q566); not on a journalized document, whose commission is posted. */
const populateCommission = (model: string): ActionDef => ({
  key: 'populate_commission', label: 'Populate Commission', command: 'populate_commission', reload: true,
  when: (r, user) => !r?.dt_journaled && isAccountingLogin(user),
  confirm: `Set the commission of this ${model} from its rep? Each line takes the rep in rep_id (or the customer's) `
    + "at the rep's rate. A rate typed on a line by hand is kept.",
  done: (result) => (result?.populated ? 'Commission populated' : 'No commission was populated'),
  isWarning: (result) => !result?.populated,
  params: () => ({}),
});

export const ACTION_CONFIGS: Record<string, ActionDef[]> = {
  // package~void_label (fulfillment/packages.py; Bill, Q872): the way out the server names, "open the package and
  // choose Workflow, Void label", for a package whose carrier label stands (requested or bought) and for the invoice
  // or order that label keeps from ending. The carrier voids it where it can; otherwise the person's reason is the record.
  package: [
    { key: 'void_label', label: 'Void label', command: 'void_label', reload: true,
      when: (r, user) => ['requested', 'bought'].includes(r?.label?.state) && isOperationsLogin(user),
      ask: { field: 'reason', words: "Why is this label void? For example: voided on the carrier's site, refund requested. "
        + 'The reason is kept on the package with your name and the time.' },
      done: (result) => (result?.asked_carrier ? 'Label voided by the carrier' : 'Label voided') },
  ],
  // alice_observation~confirm / ~refuse: the only way a proposed correction is decided, one row at a time.
  alice_observation: [
    { key: 'confirm_correction', label: 'Confirm', command: 'confirm', reload: true, when: isOpenCorrection,
      confirm: 'Save the proposed value to the record? It is saved as you, as if you had typed it there.',
      done: (result) => (result?.status === 'stale' ? 'Not confirmed' : 'Confirmed'),
      params: () => ({}) },
    { key: 'refuse_correction', label: 'Refuse', command: 'refuse', reload: true, when: isOpenCorrection,
      confirm: 'Refuse this correction? Nothing is written, and this change is not proposed again.',
      done: () => 'Refused',
      params: () => ({}) },
  ],
  // A company's own keys for a service (Bill, 2026-12-26, Q612): an owner or an admin, as the server holds it.
  connection: [
    { key: 'connection_keys', label: 'Keys', command: 'keep_keys', dialog: 'connection_keys', reload: true,
      when: (_r, user) => !!user?.is_superuser || user?.role === 'admin',
      done: (result) => (result?.status === 'active' ? 'Keys kept' : 'Keys kept. Set status to active to use this Connection') },
  ],
  contact: [...invitation, ...['customer', 'vendor', 'manufacturer', 'rep'].map(delinkFrom)],
  order: [
    { key: 'to_invoice', label: 'To Invoice', command: 'to_invoice', needs: ['invoice', 'create'], edits: true,
      confirm: 'Post this order to an invoice?',
      params: () => ({}) },
    // The packing screen: packages, cartons, weights; To Invoice with a weigh-and-count check in front (Bill, 2026-12-26, Q611).
    { key: 'pack', label: 'Pack', needs: ['invoice', 'create'], edits: true, when: (r) => !r?.dt_journaled, opens: (r) => `${PageRoutes.packing}?order=${r.id}` },
    // Hours meant for this order or its customer, applied to it (Q534); To Invoice then bills them.
    { key: 'add_time', label: 'Add Time', command: 'add_time', dialog: 'invoice_time', reload: true,
      needs: ['time_entry', 'edit'], edits: true, when: (r) => !r?.dt_journaled },
    { key: 'to_purchase', label: 'To Purchase', command: 'to_purchase', needs: ['purchase', 'create'], edits: true,
      confirm: 'Post this order to a purchase order?',
      params: (r) => ({ vendor_id: r.vendor_id || r.vendor }) },
    { key: 'spawn_workorder', label: 'To Work Order', needs: ['workorder', 'create'], edits: true,
      confirm: 'Post this order to a work order?',
      params: (r) => ({ order_id: r.id }) },
    // No blind confirm: an order with open lines is refused with them, and the two-step dialog
    // sends the count the person saw (OrderOpenLinesDialog; Bill, 2026-11-29).
    { key: 'complete_order', label: 'Complete', command: 'complete', reload: true, edits: true,
      params: () => ({}) },
    populateCommission('order'),
    { key: 'clone_record', label: 'Clone', needs: ['order', 'create'], edits: true, ...cloneOf('order') },
    ...lockAndUnlock('order'),
  ],
  invoice: [
    // One door: the journalize command refuses an incomplete invoice, or one its status holds out of the GL, with coaching.
    { key: 'journalize', label: 'Journalize', command: 'journalize', reload: true,
      confirm: 'Post this invoice to the GL (revenue, tax, COGS) and accrue its commission? This locks the invoice.',
      warns: 'journal_preview',
      params: () => ({}) },
    { key: 'add_time', label: 'Add Time', command: 'add_time', dialog: 'invoice_time', reload: true,
      when: (r) => !r?.dt_journaled },
    { key: 'unapply', label: 'Unapply', command: 'unapply', dialog: 'unapply', reload: true, when: ofAccounting,
      done: () => 'Unapplied' },
    // Its packages, on its order's packing screen: where a tracking number is corrected.
    { key: 'packages', label: 'Packages', when: (r) => r?.parent_model === 'order' && !!r?.parent_id,
      opens: (r) => `${PageRoutes.packing}?order=${r.parent_id}` },
    // invoice~credit_memo (Bill, 2026-12-30, Q897: "yes on the invoice"): the memo keeps this invoice's prices and
    // discounts and negates its quantities. Not offered on a credit memo, which the server refuses to credit or to clone.
    { key: 'credit_memo', label: 'Credit Memo', command: 'credit_memo', needs: ['invoice', 'create'],
      when: (r) => !isCreditMemo(r),
      confirm: 'Make a credit memo for this invoice? It is a new invoice at status planned with the same lines at negative '
        + 'quantities, at the prices and discounts this invoice charged. Check its quantities, then release and journalize it.',
      done: (result) => `Credit memo ${result?.invoice_ida || `#${result?.invoice_id}`} made: this is it`,
      params: () => ({}) },
    populateCommission('invoice'),
    { key: 'clone_record', label: 'Clone', when: (r) => !isCreditMemo(r), ...cloneOf('invoice') },
    ...lockAndUnlock('invoice'),
    unjournalize('invoice'),
  ],
  purchase: [
    { key: 'to_receipt', label: 'To Receipt', command: 'to_receipt',
      confirm: 'Receive what is left on this purchase?',
      params: () => ({}) },
    ...lockAndUnlock('purchase'),
    unjournalize('purchase'),
  ],
  quote: [
    { key: 'to_order', label: 'To Order', command: 'to_order', needs: ['order', 'create'], edits: true,
      confirm: 'Post this quote to an order?',
      params: () => ({}) },
    { key: 'to_invoice', label: 'To Invoice', command: 'to_invoice', needs: ['invoice', 'create'], edits: true,
      confirm: 'Post directly to invoice (over-the-counter)?',
      params: () => ({}) },
    populateCommission('quote'),
    { key: 'clone_record', label: 'Clone', needs: ['quote', 'create'], edits: true, ...cloneOf('quote') },
    ...lockAndUnlock('quote'),
  ],
  receipt: [
    // Spread is not here: it is a button in the receipt's landed panel, above the methods it
    // uses (Bill, 2026-11-26: "it emphasizes choosing method before clicking"). DbForm.spread.
    // Saving a receipt receives its goods; there is no hold (Bill, 2026-11-13).
    { key: 'journalize', label: 'Journalize', command: 'journalize', reload: true,
      confirm: 'Post what this receipt received (inventory) and what it owes the vendor (payable)? This locks the receipt.',
      params: () => ({}) },
    { key: 'unapply', label: 'Unapply', command: 'unapply', dialog: 'unapply', reload: true, when: ofAccounting,
      done: () => 'Unapplied' },
    ...lockAndUnlock('receipt'),
    unjournalize('receipt'),
  ],
  cash: [
    { key: 'journalize', label: 'Journalize', command: 'journalize', reload: true,
      confirm: 'Post this cash to the GL? This locks the cash.', when: ofAccounting,
      params: () => ({}) },
    { key: 'unapply', label: 'Unapply', command: 'unapply', dialog: 'unapply', reload: true, when: ofAccounting,
      done: () => 'Unapplied' },
    // A completed card payment, whole or in part (the server's own condition; Q819).
    { key: 'refund', label: 'Refund card', command: 'refund', dialog: 'refund', reload: true,
      when: (r, user) => isAccountingLogin(user) && !!r?.gateway_transaction_id && ['complete', 'partially-refunded'].includes(r?.status),
      done: (result) => result?.message || 'Refunded',
      isWarning: (result) => !!result?.message },
    // A refund the card processor gave no clear answer to: no other is sent until a person says (Q789).
    { key: 'settle_refund', label: 'Settle refund', command: 'settle_refund', dialog: 'settle_refund', reload: true,
      when: (r, user) => isAccountingLogin(user) && r?.status === 'refund-unknown',
      done: (result) => result?.message || 'Settled' },
    // A card charge the same, and one a crash left at processing: the invoice takes no other card payment until then.
    { key: 'settle_charge', label: 'Settle charge', command: 'settle_charge', dialog: 'settle_charge', reload: true,
      when: (r, user) => isAccountingLogin(user) && ['charge-unknown', 'processing'].includes(r?.status),
      done: (result) => result?.message || 'Settled' },
    unjournalize('cash'),
  ],
  // A balanced manual entry, started from an account of the chart, and its exact opposite (Q788).
  gl_account: [
    { key: 'journal_entry', label: 'Journal entry', command: 'journal_entry', dialog: 'journal_entry', when: ofAccounting,
      done: (result) => `Posted ${result?.entry}` },
  ],
  gl_journal: [
    { key: 'reverse_entry', label: 'Reverse entry', command: 'reverse_entry', dialog: 'reverse_entry', reload: true,
      when: (r, user) => isAccountingLogin(user) && r?.source_model === 'manual',
      done: (result) => `Reversed ${result?.entry}` },
  ],
  workorder: [
    // The note is the order's (refs.links.order): a work order made from an order offers it.
    { key: 'record_production_action', label: 'Add Production Note', dialog: 'production_note',
      when: (r) => r?.parent_model === 'order' && !!r?.parent_id },
    // Bill, 2026-09-28: a workorder journalizes on command, each event once.
    { key: 'journalize', label: 'Journalize', command: 'journalize', reload: true,
      confirm: "Post this workorder's stock moves (parts, build, scrap, counts) to the GL? This locks it.",
      params: () => ({}) },
    unjournalize('workorder'),
  ],
  // A unit's claim and service are Actions (Bill, 2026-11-29); serial_service.py.
  serial: [
    { key: 'serial_issue', label: 'Issue', command: 'issue', reload: true, dialog: 'serial_issue' },
    { key: 'serial_claim', label: 'Claim', command: 'claim', reload: true,
      confirm: 'Open a warranty claim on this unit? Out of warranty it opens marked chargeable.',
      params: () => ({}) },
    { key: 'serial_service', label: 'Service', command: 'service', reload: true,
      confirm: "Put this unit in service? It is recorded on the unit's open Action, or one is opened.", params: () => ({}) },
    { key: 'serial_resolve_customer', label: 'Resolve: back to the customer', command: 'resolve', reload: true,
      confirm: 'The unit goes back to its customer, and its open Action is completed.',
      params: () => ({ outcome: 'to-customer' }) },
    { key: 'serial_resolve_stock', label: 'Resolve: back to stock', command: 'resolve', reload: true,
      confirm: 'The unit goes back to stock (available), and its open Action is completed.',
      params: () => ({ outcome: 'to-stock' }) },
    { key: 'serial_resolve_scrap', label: 'Resolve: scrapped', command: 'resolve', reload: true,
      confirm: 'The unit is scrapped, and its open Action is completed.',
      params: () => ({ outcome: 'scrapped' }) },
  ],
  action: [
    { key: 'serial_service_from_claim', label: 'Service this unit', command: 'service', on: serialOf, reload: true,
      confirm: 'Put the unit this Action is for in service?', params: () => ({}) },
  ],
  item: [
    // An item starts unpublished, at security_level 0, seen by production and an admin; this releases it to
    // everyone whose role reads items (item~publish; Bill, 2026-12-30, Q892: "yes"). The form shows the level read only.
    { key: 'publish', label: 'Publish', command: 'publish', reload: true,
      when: (r, user) => Number(r?.security_level) === 0 && isPublisherLogin(user),
      confirm: 'Publish this item? Until now only production and an admin see it. Published, everyone whose role '
        + 'reads items sees it, and it can be sold and bought.',
      done: publishDone,
      params: () => ({}) },
    // One name, one meaning: the commerce dashboard's get_inventory_summary is the company's; this is the item's.
    { key: 'get_item_inventory_summary', label: 'Inventory Summary',
      params: (r) => ({ item_id: r.id }) },
    // Found stock with no cost comes in at 0 on live data and the admins are told (Bill, 2026-12-28, Q797).
    { key: 'value_found', label: 'Value Found Stock', command: 'value_found', reload: true,
      when: (_r, user) => !!user?.is_superuser || ['admin', 'accounting'].includes(user?.role ?? ''),
      ask: { field: 'unit_cost', words: 'Unit cost of the found stock of this item that is in at 0. The stock and the '
        + 'sales already made from it take this cost, and entries already posted are reversed and posted again.' } },
  ],
};

export async function callCommand(model: string, id: number, command: string,
                           body: Record<string, unknown>): Promise<any> {
  const { default: apiClient } = await import('@/api/axios');
  const res = await apiClient.post(`/wcapi/${model}/${id}/${command}/`, body);
  return res.data?.data?.result;
}

async function callManage(action: string, params: Record<string, unknown>): Promise<any> {
  const { default: apiClient } = await import('@/api/axios');
  const res = await apiClient.post('/wcapi/_manage/', { action, params });
  return res.data?.data;
}

interface WorkflowSelectProps {
  modelName: string;
  record?: any;
  onComplete?: (result?: any) => void;
  /** Saves unsaved edits; true when nothing is left unsaved. Every command here works from the stored record, so
   *  every one saves first, and none runs when that save is refused. Absent: a host with no edits of its own. */
  onSaveFirst?: () => Promise<boolean>;
  /** Reloads the record after a command that rewrote it. */
  onRefresh?: () => void;
  /** The server's may_edit for this record. Absent: not known, and the server answers. */
  mayEdit?: boolean;
}

const WorkflowSelect: React.FC<WorkflowSelectProps> = ({ modelName, record, onComplete, onSaveFirst, onRefresh, mayEdit }) => {
  const { hasModelAccess } = usePermissions();
  const dispatch = useDispatch();
  const navigate = useNavigate();
  const [loading, setLoading] = useState(false);
  const [unallocatedAsk, setUnallocatedAsk] = useState<UnallocatedAsk | null>(null);
  const [postUnallocated, setPostUnallocated] = useState(false);
  const [openLines, setOpenLines] = useState<{ action: ActionDef; found: OpenLines } | null>(null);
  const [dialogFor, setDialogFor] = useState<ActionDef | null>(null);
  const [completeReport, setCompleteReport] = useState<CompleteReport | null>(null);
  const user = useSelector((state: any) => state?.auth?.user as Login | null | undefined);
  const actions = (ACTION_CONFIGS[modelName] || [])
    .filter((a) => (!a.on || a.on(record) !== null) && (!a.when || a.when(record, user))
      && (!a.needs || hasModelAccess(...a.needs)) && !(a.edits && mayEdit === false));

  /** What follows a command that was taken: its words, and the record as it now is. */
  const finished = useCallback((action: ActionDef, result: any): void => {
    // The server's coaching rides on the result (a purchase born without a vendor, 2026-11-08).
    const notes = Array.isArray(result?.messages) ? result.messages.filter(Boolean) : [];
    if (action.command === 'journalize' && result?.warning) notes.push(result.warning);     // said again: the preview may not have answered
    dispatch(showToast({ message: [action.done ? action.done(result) : `${action.label} completed`, ...notes].map((m) => String(m).replace(/\.$/, '')).join('. ') + '.', type: action.isWarning?.(result) ? 'error' : 'success' }));
    if (action.command === 'complete' && result?.report && Array.isArray(result.report.lines) && result.report.lines.length) {
      setCompleteReport(result.report as CompleteReport);
    }
    onComplete?.({ ...result, _action: action.key });
    if (action.reload) onRefresh?.();
  }, [dispatch, onComplete, onRefresh]);

  /** Sends a dialog's body; a refusal is thrown for the dialog to show, which stays open with what was typed. */
  const send = (action: ActionDef) => async (body: Record<string, unknown>): Promise<void> => {
    let result;
    try {
      result = await callCommand(modelName, record.id, action.command!, body);
    } catch (err) {
      throw new Error(refusedFrom(err, `${action.label} failed`).message);
    }
    finished(action, result);
  };

  const run = useCallback(async (action: ActionDef, extra: Record<string, unknown> = {}): Promise<void> => {
    try {
      setLoading(true);
      const params = { ...(action.params ? action.params(record || {}) : {}), ...extra };
      const target = action.on ? action.on(record) : { model: modelName, id: record.id };
      if (!target) return;
      const result = action.command
        ? await callCommand(target.model, target.id, action.command, params)
        : await callManage(action.key, params);
      // Nothing was emailed and the server handed this admin the one-time link instead (no mail
      // Connection): shown once, to copy and hand over. It is not kept anywhere.
      if (typeof result?.link === 'string') window.prompt(String(result.link_note || 'Copy this link:'), result.link);
      finished(action, result);
    } catch (err: any) {
      const refusal = refusedFrom(err, `${action.label} failed`);
      const error = err?.response?.data?.error;
      if (action.command === 'complete' && (refusal.code === 'open_lines' || refusal.code === 'count_changed')
          && error && Array.isArray(error.open_lines)) {
        setOpenLines({ action, found: error as OpenLines });
        if (refusal.code === 'count_changed') dispatch(showToast({ message: refusal.message, type: 'error' }));
        return;
      }
      const unallocated = (refusal.details as any)?.unallocated;
      if (action.command === 'journalize' && refusal.code === 'unallocated_charges' && unallocated && typeof unallocated === 'object') {
        // Not refused for good: the person sees what is unapplied and may post it (Bill, 2026-11-25).
        setPostUnallocated(false);
        setUnallocatedAsk({ action, unallocated });
        return;
      }
      if (action.command === 'to_invoice' && refusal.code === 'nothing_in_stock' && !extra.beyond_stock) {
        // Warned, not refused: the person may take stock below zero (Bill, 2026-12-17).
        if (confirm(`${refusal.message}\n\nInvoice it anyway?`)) await run(action, { ...extra, beyond_stock: true });
        return;
      }
      if (action.command === 'invite' && refusal.code === 'has_login' && (refusal.details as any)?.command === 'reset') {
        // They have a password already: what can be sent again is the link to choose a new one.
        if (confirm(`${refusal.message}\n\nEmail that link to ${record?.email} now?`)) {
          try {
            dispatch(showToast({ message: await requestReset(record.email), type: 'success' }));
          } catch (e) {
            dispatch(showToast({ message: refusedFrom(e, 'The link was not sent').message, type: 'error' }));
          }
        }
        return;
      }
      dispatch(showToast({ message: refusal.message, type: 'error' }));
    } finally {
      setLoading(false);
    }
  }, [record, modelName, dispatch, finished]);

  const choose = useCallback(async (key: string) => {
    const action = actions.find(a => a.key === key);
    if (!action) return;

    if (action.dialog) {
      if (onSaveFirst && !(await onSaveFirst())) return;
      setDialogFor(action);
      return;
    }

    // A conversion asks no quantities (Bill, 2026-11-13): the server takes what each line has
    // left, an invoice up to what is in stock, and says what did not ship.
    if (action.confirm && !confirm(action.confirm)) return;
    const typed = action.ask ? window.prompt(action.ask.words)?.trim() : '';
    if (action.ask && !typed) return;
    const answered = action.yesNo
      ? { [action.yesNo.field]: action.yesNo.when(record) && confirm(action.yesNo.words) } : {};
    if (onSaveFirst && !(await onSaveFirst())) return;
    if (action.opens) { navigate(action.opens(record)); return; }
    if (action.warns) {
      // Asked after the save, so it is said of what will be posted (Bill, 2027-01-01, Q931: "warn").
      const { warning } = await callCommand(modelName, record.id, action.warns, {}).catch(() => null) ?? {};
      if (warning && !confirm(`${warning}\n\n${action.label} it anyway?`)) return;
    }
    await run(action, { ...(action.ask ? { [action.ask.field]: typed } : {}), ...answered });
  }, [actions, record, modelName, dispatch, run, onSaveFirst, navigate]);

  const handleChange = useCallback(async (e: React.ChangeEvent<HTMLSelectElement>) => {
    const key = e.target.value;
    if (!key) return;
    e.target.value = ''; // reset select
    await choose(key);
  }, [choose]);

  if (!actions.length) return null;

  const askDialog = unallocatedAsk && (
    <div role="dialog" aria-modal="true" data-wc="unallocated-charges"
      style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
      <div style={{ background: 'var(--db-surface, #fff)', color: 'var(--db-text, #212529)', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 6, padding: 16, minWidth: 340, maxWidth: 480 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>unallocated</div>
        <p style={{ margin: '0 0 8px' }}>
          These charges are not on the lines' landed. Spread them, or post them: each amount goes to the
          unallocated-receipt account (gl_defaults.unallocated_receipt) against received_not_billed, and
          the receipt and the journal record who confirmed it.
        </p>
        <table style={{ borderCollapse: 'collapse', marginBottom: 8 }}>
          <tbody>
            {Object.entries(unallocatedAsk.unallocated).map(([comp, amount]) => (
              <tr key={comp}>
                <td style={{ padding: '2px 12px 2px 0', fontWeight: 600 }}>{comp}</td>
                <td style={{ padding: 2, textAlign: 'right' }}>{Number(amount).toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <label style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 12 }}>
          <input type="checkbox" checked={postUnallocated} onChange={(e) => setPostUnallocated(e.target.checked)}
            data-wc-field="post_unallocated" />
          post_unallocated: journalize and post these amounts
        </label>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <button type="button" onClick={() => setUnallocatedAsk(null)}
            style={{ padding: '2px 10px', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 4 }}>Cancel</button>
          <button type="button" disabled={!postUnallocated || loading}
            onClick={() => { const { action } = unallocatedAsk; setUnallocatedAsk(null); run(action, { post_unallocated: true }); }}
            style={{ padding: '2px 10px', borderRadius: 4, background: postUnallocated ? 'var(--db-accent, #2563eb)' : 'var(--db-surface-alt, #f1f3f5)', color: postUnallocated ? '#fff' : 'inherit' }}>
            Journalize</button>
        </div>
      </div>
    </div>
  );

  return (
    <>
    {askDialog}
    {dialogFor?.dialog === 'production_note' && (
      <ProductionNoteDialog busy={loading} onCancel={() => setDialogFor(null)}
        onAdd={(text) => { const action = dialogFor; setDialogFor(null); run(action, { order_id: record?.parent_id, action_text: text }); }} />
    )}
    {dialogFor?.dialog === 'serial_issue' && (
      <SerialIssueDialog busy={loading} onCancel={() => setDialogFor(null)}
        onIssue={(body) => { const action = dialogFor; setDialogFor(null); run(action, { ...body }); }} />
    )}
    {dialogFor?.dialog === 'invoice_time' && (
      <InvoiceTimeDialog model={modelName === 'order' ? 'order' : 'invoice'} invoiceId={Number(record?.id)} busy={loading} onCancel={() => setDialogFor(null)}
        onAdd={(body) => { const action = dialogFor; setDialogFor(null); run(action, { ...body }); }} />
    )}
    {dialogFor?.dialog === 'connection_keys' && (
      <ConnectionKeysDialog busy={loading} onCancel={() => setDialogFor(null)}
        load={() => callCommand('connection', Number(record?.id), 'keys', {})}
        reveal={user?.is_superuser ? (key) => callCommand('connection', Number(record?.id), 'reveal_key', { key }) : undefined}
        onKeep={(keys) => { const action = dialogFor; setDialogFor(null); run(action, { keys }); }} />
    )}
    {dialogFor?.dialog === 'unapply' && (
      <UnapplyDialog model={modelName} load={() => callCommand(modelName, Number(record?.id), 'applied', {})}
        onSend={send(dialogFor)} onClose={() => setDialogFor(null)} />
    )}
    {dialogFor?.dialog === 'refund' && (
      <RefundDialog load={(body) => callCommand(modelName, Number(record?.id), 'refund_preview', body)}
        onSend={send(dialogFor)} onClose={() => setDialogFor(null)} />
    )}
    {dialogFor?.dialog === 'settle_charge' && <SettleChargeDialog onSend={send(dialogFor)} onClose={() => setDialogFor(null)} />}
    {dialogFor?.dialog === 'settle_refund' && <SettleRefundDialog onSend={send(dialogFor)} onClose={() => setDialogFor(null)} />}
    {dialogFor?.dialog === 'reverse_entry' && (
      <ReverseEntryDialog entry={String(record?.ida ?? '')} onSend={send(dialogFor)} onClose={() => setDialogFor(null)} />
    )}
    {dialogFor?.dialog === 'journal_entry' && (
      <JournalEntryDialog account={record?.ida} onSend={send(dialogFor)} onClose={() => setDialogFor(null)} />
    )}
    {completeReport && <OrderCompleteReport report={completeReport} onClose={() => setCompleteReport(null)} />}
    {openLines && (
      <OrderOpenLinesDialog found={openLines.found} busy={loading} onCancel={() => setOpenLines(null)}
        onConfirm={(count) => { const { action } = openLines; setOpenLines(null); run(action, { confirm_open_lines: count }); }} />
    )}
    <select
      onChange={handleChange}
      disabled={loading || !record?.id}
      className="text-xs px-1 py-0.5 rounded cursor-pointer"
      style={{
        background: 'var(--db-surface-alt, #f1f3f5)',
        color: 'var(--db-text, #212529)',
        border: '1px solid var(--db-border, #dee2e6)',
      }}
      title="Workflow: act on this record"
    >
      <option value="">Workflow</option>
      {actions.map(a => (
        <option key={a.key} value={a.key}>{a.label}</option>
      ))}
    </select>
    </>
  );
};

export default WorkflowSelect;
export { WorkflowSelect };
