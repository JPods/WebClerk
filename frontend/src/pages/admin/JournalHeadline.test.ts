import { describe, expect, it } from 'vitest';
import { headline, type JournalDoc, type Preview } from './JournalEntriesPanel';

const entry = (account: string, debit: number, credit: number) => ({ account, name: account, debit, credit, purpose: '' });
const preview = (more: Partial<Preview>): Preview => ({
  posted: false, debits: 100, credits: 100, balanced: true, note: '',
  entries: [entry('1190-ar_of_this_customer', 100, 0), entry('4000-sales_revenue', 0, 100)], ...more,
});
const doc = (model: JournalDoc['model']): JournalDoc => ({ model, id: 1, ida: '1001' });

describe('the journal panel headline (L2c-043)', () => {
  it('is the figure the server names, whatever account the customer posts to', () => {
    expect(headline(doc('invoice'), preview({ headline: 'customer_owes', headline_amount: 100 })))
      .toBe('Invoice 1001: we sold goods — the customer owes us $100.00');
  });

  it('says a credit as a credit, and a workorder by its name only', () => {
    expect(headline(doc('invoice'), preview({ headline: 'customer_credited', headline_amount: 25 })))
      .toBe('Invoice 1001: a credit — we owe the customer $25.00');
    expect(headline(doc('workorder'), preview({ headline: '' }))).toBe('Workorder 1001');
  });

  it('claims nothing when there is no entry', () => {
    expect(headline(doc('cash'), preview({ entries: [], headline: 'customer_paid', headline_amount: 5 }))).toBe('Cash 1001');
  });
});
