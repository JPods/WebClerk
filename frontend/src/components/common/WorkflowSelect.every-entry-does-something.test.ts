/** Every Workflow entry does something when chosen: it runs a command or a _manage action on the server, opens a
 *  dialog that gathers the command's body, or opens a screen. The purchase's "Create Serial" and the invoice's "Assign Serial" did none of
 *  these and answered "dialog not yet implemented in toolbar" (browser pass 2026-12-30, defect 5). */
import { describe, expect, it } from 'vitest';
import { ACTION_CONFIGS } from './WorkflowSelect';

describe('Workflow entries', () => {
  const all = Object.entries(ACTION_CONFIGS).flatMap(([model, entries]) => entries.map((entry) => ({ model, entry })));

  it('none is a placeholder for a dialog that was never built', () => {
    // An entry runs its command, opens its dialog or its screen, or runs the _manage action its key names.
    const idle = all.filter(({ entry }) => 'needsDialog' in entry).map(({ model, entry }) => `${model}: ${entry.label}`);
    expect(idle).toEqual([]);
  });
  it('offer no serial entry on a purchase or an invoice: serial numbers are named on the line of a receipt or an invoice', () => {
    for (const model of ['purchase', 'invoice', 'receipt']) {
      expect((ACTION_CONFIGS[model] || []).map((a) => a.label).filter((label) => /serial/i.test(label))).toEqual([]);
    }
  });
});
