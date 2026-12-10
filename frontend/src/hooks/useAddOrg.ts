/**
 * useAddOrg — a customer or vendor made from a search that found none (Bill, 2026-12-08: "they
 * should be able to create a customer, but is must be in a segragated dialog. Same with
 * purchases and vendors"; 2026-12-09: "I should have an option to add customer that will open a
 * dialog customer entry").
 *
 * The typed text names the org, and it opens in its own window: it is filled in and saved there
 * as its own record, never through the document that asked for it. The caller puts the returned
 * record in its field.
 */
import { useCallback } from 'react';
import { makeIn } from '@/services/madeIn';
import { useWindowManagerSafe } from '@/context/WindowManagerContext';
import { getModelDetailPath, getModelWindowPreset, getModelWindowTitle } from '@/apps/common/components/panels/getModelDetailPath';

export const ORGS = ['customer', 'vendor', 'manufacturer', 'rep'];

export function useAddOrg() {
  const windowManager = useWindowManagerSafe();
  return useCallback(async (model: string, typed: string): Promise<Record<string, any>> => {
    const company = typed.trim();
    const made = await makeIn(model, null, company ? { company } : {});
    const record: Record<string, any> = { ...(made.record || {}), ...(company ? { company } : {}), id: made.id };
    windowManager?.ensureWindow(getModelDetailPath(model, made.id),
      getModelWindowTitle(model, made.id, record.ida, record.company), getModelWindowPreset(model));
    return record;
  }, [windowManager]);
}
