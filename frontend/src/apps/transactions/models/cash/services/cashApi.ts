/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
/**
 * Cash API service — WCAPI SDK calls for the cash model.
 *
 * Follows the same pattern as orderApi.ts / invoiceApi.ts.
 * Direct REST calls are used only for cash-specific actions
 * not covered by the generic wcapi SDK.
 */
import { getRecords, getRecord, saveRecord, deleteRecord, createRecord, refusedFrom } from '@/api/wcapi';
import apiClient from '@/api/axios';
import type { Cash, UpdateCashRequest } from '../types/Cash';

const MODEL = 'cash';

export const fetchCashEntries = async (params?: Record<string, unknown>) => {
  const res = await getRecords(MODEL, params);
  return { status: 200, data: { items: res.results || [] } };
};

export const fetchCash = async (id: number): Promise<Cash> => {
  const res = await getRecord(MODEL, id);
  return res?.record ?? res;
};

export const updateCash = async (id: number, data: UpdateCashRequest) =>
  saveRecord(MODEL, { ...data, id });

export const deleteCash = async (id: number) =>
  deleteRecord(MODEL, id);

/** Fetch public gateway config (environment_key for Spreedly SDK). The answer is in the envelope's `data`,
 *  as every wcapi answer is: read one level up, the key was never found and no card form opened. */
export const fetchGatewayConfig = async () => {
  const res = await apiClient.get('/wcapi/cash/gateway-config/');
  return res.data.data as {
    environment_key: string;
    test_mode: boolean;
    /** Why cards cannot be taken, in the server's words; '' when they can. */
    why_not: string;
    currency: string;
    /** Whether a card may carry a surcharge: the form then asks what it is before the pay. */
    dual_pricing: { enabled: boolean };
  };
};

/**
 * Pay an invoice by card (Bill, 2026-09-26, plan §13a): save the Cash fully populated except
 * its money, for its id; then pay. The amount is held in metadata.payservice until the gateway
 * says yes, and only then moves into the Cash's amount and applies to the invoice.
 *   POST /wcapi/cash/                       {}  (`new`: the empty Cash, config.is_new)
 *   PUT  /wcapi/cash/<id>/                  {purpose: 'connection-payservice', invoice_id, method}
 *   POST /wcapi/cash/<id>/charge_preview/   {amount, payment_method_token}: the surcharge and the total; writes nothing
 *   POST /wcapi/cash/<id>/pay/              {amount, payment_method_token, charged: the total the payer saw}
 * The gateway is called after the Cash is committed; a second pay of the same Cash is
 * refused, so a double-click cannot charge twice. A completed charge applies itself to
 * the invoice. `status` is the Cash's after the charge: complete, failed or processing.
 */
export const startCardCash = async (invoiceId: number): Promise<number> => {
  // `new` makes the Cash; its fields are the next save (Bill, 2026-09-26). No money yet.
  const saved: any = await createRecord(MODEL, {
    purpose: 'connection-payservice', invoice_id: invoiceId, method: 'card',
  });
  return saved?.id ?? saved?.record?.id;
};

/** What a pay with this card would charge (Bill, 2026-12-28, Q793: shown before the charge). */
export interface ChargePreview { amount: number; surcharge: number; charged: number; card_type: string; disclosure: string }

export const previewCardCharge = async (cashId: number, amount: number, paymentMethodToken: string): Promise<ChargePreview> => {
  const res = await apiClient.post(`/wcapi/cash/${cashId}/charge_preview/`, {
    amount,
    payment_method_token: paymentMethodToken,   // secret-guard:allow — a variable; the token exists only at runtime
  });
  return res.data.data.result;
};

export const payCardCash = async (cashId: number, amount: number, paymentMethodToken: string, charged?: number) => {
  const res = await apiClient.post(`/wcapi/cash/${cashId}/pay/`, {
    amount,
    payment_method_token: paymentMethodToken,   // secret-guard:allow — a variable; the token exists only at runtime
    ...(charged !== undefined && { charged }),
  });
  // The record is what the payer's role views of the Cash; the processor's sentence is the
  // pay's own word (result.message), for a customer does not view gateway_response.
  const record = res.data?.data?.record ?? {};
  return {
    cash_id: cashId,
    status: record.status as string,
    message: (res.data?.data?.result?.message ?? '') as string,
  };
};

/**
 * Add cash from a document (release #9, Bill 2026-09-26): POST /wcapi/<model>/<id>/add_cash/.
 * amount is what the document is paid (+) or credited (−). The Cash is saved, then applied on an
 * invoice or receipt; a refused apply keeps the Cash and says why (result.applied.state
 * 'refused'). An order's cash is a deposit. A refusal of the save throws the server's sentence.
 */
export const addCash = async (
  model: 'order' | 'invoice' | 'receipt',
  id: number,
  body: { amount: number | string; method?: string; reference?: string; reason?: string; date?: string;
          /** Invoice only: write off what the payment leaves open, in the same command. */
          write_off_rest?: boolean },
) => {
  try {
    const res = await apiClient.post(`/wcapi/${model}/${id}/add_cash/`, body);
    return res.data?.data?.result ?? res.data?.data;
  } catch (err) {
    throw new Error(refusedFrom(err, 'Cash not added').message);
  }
};

/** Apply money already recorded to an invoice or a receipt by rule: {cash_id, amount} = that payment (a
 *  customer's cash, a vendor's prepayment); none = an invoice's customer's cash, oldest first. */
export const applyBalance = async (model: 'invoice' | 'receipt', id: number, body: { cash_id?: number; amount?: number | string; reason?: string } = {}) => {
  try {
    const res = await apiClient.post(`/wcapi/${model}/${id}/apply_balance/`, body);
    return res.data?.data?.result ?? res.data?.data;
  } catch (err) {
    throw new Error(refusedFrom(err, 'Not applied').message);
  }
};
