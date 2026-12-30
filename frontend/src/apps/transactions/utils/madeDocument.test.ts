import { describe, expect, it } from 'vitest';
import { ACTION_CONFIGS, cloneDone } from '@/components/common/WorkflowSelect';
import { madeDocument } from './madeDocument';

/** What <model>~clone answers (core/services/record_clone.py). */
const cloned = { clone_id: 233, clone_ida: '1094-so', model_name: 'order', source_id: 188, source_ida: '1041-so', lines_cloned: 2, not_saved: [], messages: [] };

describe('what a command made is what the form opens next', () => {
  it('a conversion: the document it made', () => {
    expect(madeDocument({ invoice_id: 12 })).toEqual({ model: 'invoice', id: 12 });
  });
  it('a clone: the copy, of whatever model was cloned', () => {
    expect(madeDocument(cloned)).toEqual({ model: 'order', id: 233 });
    expect(madeDocument({ ...cloned, model_name: 'quote' })).toEqual({ model: 'quote', id: 233 });
    expect(madeDocument({ ...cloned, model_name: 'invoice', _action: 'clone_record' })).toEqual({ model: 'invoice', id: 233 });
  });
  it('anything else: nothing', () => {
    expect(madeDocument({ status: 'released' })).toBeNull();
    expect(madeDocument(null)).toBeNull();
  });
});

describe('Clone says which record the copy is', () => {
  it('names the copy by its number', () => {
    expect(cloneDone(cloned)).toBe('Copied: this is the copy, order 1094-so');
    expect(cloneDone({ ...cloned, clone_ida: '' })).toBe('Copied: this is the copy, order #233');
  });
  it('says the comments came along when the server copied them, and nothing of them otherwise', () => {
    expect(cloneDone({ ...cloned, comments_cloned: 3 })).toBe('Copied: this is the copy, order 1094-so, with the 3 comments');
    expect(cloneDone({ ...cloned, comments_cloned: 1 })).toBe('Copied: this is the copy, order 1094-so, with the comment');
    expect(cloneDone({ ...cloned, comments_cloned: 0 })).toBe('Copied: this is the copy, order 1094-so');
    // No role's copy drops them any more, so nothing is read from not_saved (Bill, 2026-12-30, Q885).
    expect(cloneDone({ ...cloned, not_saved: ['comments.public'] })).toBe('Copied: this is the copy, order 1094-so');
  });
  it('on an order, a quote and an invoice alike', () => {
    for (const model of ['order', 'quote', 'invoice']) {
      const [entry] = ACTION_CONFIGS[model].filter((a) => a.label === 'Clone');
      expect(entry.done).toBe(cloneDone);
      expect(entry.command).toBe('clone');                 // POST /wcapi/<model>/<id>/clone/, an invoice too
      expect(entry.yesNo?.field).toBe('include_comments');
    }
  });
});
