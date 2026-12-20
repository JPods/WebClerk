import { getRecords } from './wcapi';

/** The most rows the server gives at once. */
const READ_SIZE = 1000;

/** Every record a query matches, read page by page. A short read is an error: a list must not leave
 *  records out unsaid (Bill, 2026-12-20: no artificial gaps). */
export async function readEveryPage(
  read: (page: { limit: number; offset: number }) => Promise<{ results?: any[]; total?: number } | undefined>,
): Promise<any[]> {
  const found = new Map<unknown, any>();
  let total = 0;
  for (let offset = 0; offset === 0 || offset < total; offset += READ_SIZE) {
    const reply = await read({ limit: READ_SIZE, offset });
    const rows = reply?.results ?? [];
    total = reply?.total ?? rows.length;
    rows.forEach((r) => found.set(r.id ?? found.size, r));
  }
  if (found.size !== total) throw new Error(`read ${found.size} of the list's ${total} records; try again`);
  return [...found.values()];
}

/** Every record of a model that the filters match, oldest first unless `ordering` says otherwise. */
export const everyRecord = (model: string, params: Record<string, unknown> = {}): Promise<any[]> =>
  readEveryPage((page) => getRecords(model, { ordering: 'id', ...params, ...page }) as Promise<any>);
