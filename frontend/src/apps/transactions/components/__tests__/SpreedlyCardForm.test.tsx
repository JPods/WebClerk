import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({ config: {} as Record<string, unknown>, start: vi.fn(), preview: vi.fn(), pay: vi.fn() }));
const SERVER_SAYS = 'Card payments are not set up: no Spreedly Connection is in use. (the server\'s words)';
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('../../models/cash/services/cashApi', () => ({
  fetchGatewayConfig: () => Promise.resolve(api.config),
  startCardCash: api.start, previewCardCharge: api.preview, payCardCash: api.pay,
}));

import SpreedlyCardForm from '../SpreedlyCardForm';

afterEach(() => { cleanup(); api.pay.mockClear(); });

describe('SpreedlyCardForm', () => {
  it('shows the server\'s own words when cards cannot be taken, and no card fields', async () => {
    api.config = { environment_key: '', test_mode: true, why_not: SERVER_SAYS, currency: 'USD', dual_pricing: { enabled: false } };
    const { container } = render(<SpreedlyCardForm invoiceId={1} amount={10} />);
    expect(await screen.findByText(SERVER_SAYS)).toBeTruthy();
    expect(screen.queryByText(/not configured/i)).toBeNull();
    expect(container.querySelector('#spreedly-number')).toBeNull();
  });

  // The card is entered in Spreedly's own fields: the SDK hands back its token.
  const enterCard = async (surcharges: boolean, answer = { cash_id: 5, status: 'complete', message: '' }) => {
    const on: Record<string, (v?: unknown) => void> = {};
    window.Spreedly = { init: vi.fn(), on: (name: string, does: never) => { on[name] = does; },
      tokenizeCreditCard: vi.fn(), removeHandlers: vi.fn() } as never;
    api.config = { environment_key: 'env', test_mode: true, why_not: '', currency: 'USD', dual_pricing: { enabled: surcharges } };
    api.start.mockResolvedValue(5);
    api.pay.mockResolvedValue(answer);
    const paid = vi.fn();
    render(<SpreedlyCardForm invoiceId={1} amount={100} onSuccess={paid} />);
    await waitFor(() => expect(on.paymentMethod).toBeTruthy());
    on.paymentMethod('pm-1');
    return paid;
  };

  it('shows the surcharge and the total, and charges only when the payer then pays that total', async () => {
    api.preview.mockResolvedValue({ amount: 100, surcharge: 3.5, charged: 103.5, card_type: 'credit', disclosure: 'Cards add 3.5%' });
    const paid = await enterCard(true);
    expect(await screen.findByText('Cards add 3.5%')).toBeTruthy();
    expect(screen.getByText('$3.50')).toBeTruthy();
    expect(api.pay).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Pay $103.50' }));
    await waitFor(() => expect(paid).toHaveBeenCalledWith(5));
    expect(api.pay).toHaveBeenCalledWith(5, 100, 'pm-1', 103.5);
  });

  it('charges the amount at once where there is no surcharge: a debit card, or a company that adds none', async () => {
    api.preview.mockResolvedValue({ amount: 100, surcharge: 0, charged: 100, card_type: 'debit', disclosure: '' });
    const paid = await enterCard(true);
    await waitFor(() => expect(paid).toHaveBeenCalledWith(5));
    expect(api.pay).toHaveBeenCalledWith(5, 100, 'pm-1', undefined);
    cleanup();
    api.preview.mockClear();
    const again = await enterCard(false);
    await waitFor(() => expect(again).toHaveBeenCalledWith(5));
    expect(api.preview).not.toHaveBeenCalled();
  });

  it('says that the outcome is not known, in the server\'s words, and does not call it paid', async () => {
    const paid = await enterCard(false, { cash_id: 5, status: 'charge-unknown', message: 'Do not pay again: zz' });
    expect(await screen.findByText('Do not pay again: zz')).toBeTruthy();
    expect(paid).not.toHaveBeenCalled();
  });
});
