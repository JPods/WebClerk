/**
 * The "Email … to Customer" reports on a list (Report.config.action email_documents; Bill, Q835): asks first, with
 * how many, then emails each selected document through its own command and says which went and why another did not.
 */
import { manageAction } from '@/api/wcapi';

interface Row { id: number; ida: string }
export interface EmailAnswer { sent: Row[]; refused: (Row & { message: string })[] }

/** The server sends this many in one request at most (backend email_documents.MOST). */
export const PART = 10;

export const question = (model: string, count: number): string =>
  `Email ${count} ${model}${count === 1 ? '' : 's'} to ${count === 1 ? 'its contact' : 'their contacts'} now?`;

/** The whole selection, a part at a time. A part whose answer did not come may have been sent in part: it says so,
 *  and nothing after it is sent. */
export async function emailDocuments(model: string, ids: number[]): Promise<EmailAnswer & { stopped: string }> {
  const all: EmailAnswer = { sent: [], refused: [] };
  for (let at = 0; at < ids.length; at += PART) {
    const part = ids.slice(at, at + PART);
    try {
      const answer = await manageAction('email_documents', { model, ids: part }) as EmailAnswer;
      all.sent.push(...answer.sent);
      all.refused.push(...answer.refused);
    } catch (e: any) {
      const status = e?.response?.status;
      const why = e?.response?.data?.message || e?.message || String(e);
      const left = ids.length - at;
      return { ...all, stopped: status
        ? `Stopped: ${why} ${left} not emailed.`
        : `Stopped: no answer came (${why}). Of the last ${left}, up to ${part.length} may have been emailed; each one's process comments say.` };
    }
  }
  return { ...all, stopped: '' };
}

export function answerText(model: string, { sent, refused, stopped }: EmailAnswer & { stopped: string }): string {
  return [`${sent.length} ${model}${sent.length === 1 ? '' : 's'} emailed.`,
    ...(refused.length ? [`${refused.length} not emailed:`, ...refused.map((r) => r.message)] : []),
    ...(stopped ? [stopped] : [])].join('\n');
}
