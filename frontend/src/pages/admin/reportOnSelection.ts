/**
 * A report that acts on the records a person chose (Report.config.action email_documents, inventory_adjustment_list):
 * the one way it is run. A list hands it the rows that are selected; a record's own page hands it that record.
 *
 * The record page once built its request from Report.config.params_from_record, which the server does not hand to a
 * reader, so from an open record the request named no record (browser pass 2026-12-30, defect 3).
 */
import { ADJUSTMENT_LIST, askWithBom, downloadAdjustmentList } from './adjustmentList';
import { answerText, emailDocuments, question } from './emailDocuments';

export const EMAIL_DOCUMENTS = 'email_documents';

export interface SelectionAnswer {
  message: string;
  type: 'success' | 'error' | 'info';
  /** The server was asked: the records may have changed. */
  ran: boolean;
}

interface SelectionReport { name?: string; config?: Record<string, any> | null }

export const actsOnSelection = (action: unknown): boolean => action === EMAIL_DOCUMENTS || action === ADJUSTMENT_LIST;

/** Runs the report on these records. Null when the person answered no to its question, or when `saveFirst` is refused.
 *  `ask`: the question for an open record, in the report's own words (Report.config.confirm).
 *  `saveFirst`: saves what is typed on the open record, so what is sent is what is on the screen. */
export async function runOnSelection(report: SelectionReport, model: string, ids: number[], ask?: string,
                                     saveFirst?: () => Promise<boolean>): Promise<SelectionAnswer | null> {
  const action = report.config?.action;
  if (action === EMAIL_DOCUMENTS) {
    if (!ids.length) return { message: `${report.name}: select the ${model}s to email first`, type: 'info', ran: false };
    if (!confirm(ask || question(model, ids.length))) return null;
    if (saveFirst && !(await saveFirst())) return null;
    const answer = await emailDocuments(model, ids);
    return { message: answerText(model, answer), type: answer.refused.length || answer.stopped ? 'error' : 'success', ran: true };
  }
  if (action === ADJUSTMENT_LIST) {
    if (!ids.length) return { message: `${report.name}: select the items to list first`, type: 'info', ran: false };
    const withBom = askWithBom();
    if (withBom === null) return null;
    if (saveFirst && !(await saveFirst())) return null;
    try {
      return { message: await downloadAdjustmentList(ids, withBom), type: 'success', ran: true };
    } catch (e: any) {
      return { message: `${report.name}: ${e?.response?.data?.message || e?.message || e}`, type: 'error', ran: true };
    }
  }
  throw new Error(`${report.name}: ${String(action)} is not a report that acts on a selection`);
}
