/**
 * The items that carry a code exactly as scanned or typed (case aside): by item number, else by sku, else
 * by the item's own QR value. A keyword search ranks and matches parts of a code, so its first hit may be
 * another item. sku and qr_code are not unique: more than one item back means the person chooses.
 */
import { getRecords } from './wcapi';

const CODE_FIELDS = ['ida', 'sku', 'qr_code'] as const;

export async function itemsWithCode(code: string): Promise<any[]> {
  const wanted = code.trim();
  if (!wanted) return [];
  for (const field of CODE_FIELDS) {
    const reply: any = await getRecords('item', { [`${field}__iexact`]: wanted, limit: 5 });
    const items: any[] = reply?.results || reply?.data || [];
    if (items.length) return items;
  }
  return [];
}
