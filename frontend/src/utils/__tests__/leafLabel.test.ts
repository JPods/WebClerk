import { describe, expect, it } from 'vitest';
import { leafLabel } from '../leafLabel';
import { fieldLabel } from '@/apps/common/components/panels/cellFormat';

describe('Q804: a nested field is called by the part of its name that says something', () => {
  it.each([
    ['phones.bill_to.number', 'bill_to'],
    ['insurance.claim.number', 'claim'],
    ['by_category.billing.value', 'billing'],
    ['description.en', 'description'],
    ['specs[2].value', 'specs'],
  ])('%s is %s, on a form and in a list', (field, label) => {
    expect(leafLabel(field)).toBe(label);
    expect(fieldLabel(field)).toBe(label);
  });

  it.each([
    ['totals.tax', 'tax'], ['addresses.bill_to.full_address', 'full_address'], ['emails.bill_to.email', 'email'],
    ['number', 'number'], ['status', 'status'],
  ])('%s keeps its own name, %s', (field, label) => expect(leafLabel(field)).toBe(label));

  it('a list still names a plain leaf with its branch', () => expect(fieldLabel('totals.tax')).toBe('totals.tax'));
});
