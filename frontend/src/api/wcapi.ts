/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import apiClient from "./axios";
import { windowChannel } from '@/utils/windowChannel';
import { resolveModelName } from "./modelNameResolver";
import { validateEnvelope } from "../utils/validateEnvelope";
import { transactionBody } from "./transactionBody";
import { checkJsonLimits, describeJsonLimitProblems, loadJsonLimits } from "../utils/jsonLimits";
import { MAX_PAYLOAD_BYTES } from "../constants/envelopeLimits";
import { computeAthenaToken } from "../utils/athenaToken";

// Re-export model name utilities for convenience
export {
  resolveModelName,
  urlToModelName,
  modelNameToUrl,
  parseRestfulPath,
  getTransactionType,
} from "./modelNameResolver";

// Basic API envelope type
export interface ApiEnvelope<T = any> {
  status: string;
  error?: any | null;
  code: number;
  message: string;
  data: T;
}

export interface ModelNamesPayload {
  model_names: string[];
  /** Each model's app and kind (the parades group by app) */
  models: { name: string; app: string; kind: string; label: string }[];
  count: number;
  /** The database views this installation has, by name, for those who may query them */
  views?: Record<string, { label?: string; columns?: { field: string }[] }>;
}

export interface ModelDetailPayload {
  model: {
    model_name: string;
    fields?: Array<{ name: string; type?: string }>;
    [k: string]: any;
  };
}

export interface GetListPayload {
  model_name: string;
  results: any[];
  total: number;
  limit?: number | null;
  offset?: number;
}

export interface GetDetailPayload {
  model_name: string;
  record: any;
  related?: Record<string, any[]>;
}

type GetRecordsOptions = {
  cacheExempt?: "default-company";
};

/** A refusal as the door answers it: HTTP status, the door's code, its coaching sentence,
 *  and the details. The sentence is `message`; `error` is an object and never shown raw. */
export interface Refusal {
  status: number | null;
  code: string | null;
  message: string;
  details: unknown;
}

export function refusedFrom(err: any, fallback = 'Request failed'): Refusal {
  const data = err?.response?.data;
  const error = data?.error;
  const message =
    (typeof data?.message === 'string' && data.message) ||
    (typeof data === 'string' && data) ||
    (typeof error === 'string' && error) ||
    err?.message ||
    fallback;
  const details = error && typeof error === 'object' ? error.details : undefined;
  // Some answers carry only a label in `message` ("Invalid field values") and the cause
  // in details — a string, or {field: [msgs]}. Name the cause unless the sentence already does.
  const cause = describeDetails(details);
  return {
    status: err?.response?.status ?? null,
    code: (error && typeof error === 'object' && error.code) || null,
    // A cause that already holds the sentence ("terms: <sentence>") is said alone, not twice. A message that is
    // itself a sentence is whole: its details (ids, a status, who holds it) are for the program, and stay in
    // `details`. Only a bare label ("Invalid field values") is given its cause.
    message: !cause || message.includes(cause) ? message : cause.includes(message) ? cause
      : isSentence(message) ? message : `${message}: ${cause}`,
    details,
  };
}

/** Ends as a sentence does: a full stop, question or exclamation mark, a closing quote or bracket after it allowed. */
const isSentence = (message: string): boolean => /[.!?]["')\]]*$/.test(message.trim());

function describeDetails(details: unknown): string {
  if (typeof details === 'string') return details;
  if (Array.isArray(details)) return details.filter((d) => typeof d === 'string').join('; ');
  if (details && typeof details === 'object') {
    // A record in the details is for the program; the sentence already names it to the person.
    return Object.entries(details as Record<string, unknown>)
      .map(([field, v]) => [field, (Array.isArray(v) ? v : [v]).filter((x) => !x || typeof x !== 'object')] as const)
      .filter(([, said]) => said.length)
      .map(([field, said]) => `${field}: ${said.join(', ')}`)
      .join('; ');
  }
  return '';
}

function getBackendErrorMessage(err: any, fallback: string): string {
  const data = err?.response?.data;
  if (!data) {
    return err?.message || fallback;
  }

  if (typeof data === "string") {
    return data;
  }

  const detail = data?.detail;

  if (detail === "Transfer quantity exceeds source remaining") {
    const sourceModel = data?.source_model || "source";
    const sourceLineId = data?.source_line_id;
    const requested = data?.requested;
    const remaining = data?.remaining;
    if (
      sourceLineId !== undefined &&
      requested !== undefined &&
      remaining !== undefined
    ) {
      return `Transfer failed: ${sourceModel} line #${sourceLineId} requested ${requested} but only ${remaining} remaining`;
    }
  }

  if (typeof detail === 'string' && detail) return detail;
  return refusedFrom(err, fallback).message;
}

/**
 * The REST channel lives at /wcapi/ — one mount, no fallback.
 */
/** Reads in flight, by path and params. The same read asked again before the first answers
 *  shares that answer — a page's panels each read their parent record at once (12 reads of one
 *  contact on load, the panel sweep 2026-10-28). Nothing is kept after the answer: wcapi reads
 *  are never cached. */
const inFlight = new Map<string, Promise<unknown>>();

async function wcapiGet<T>(path: string, config?: any): Promise<T> {
  const key = `${path}?${JSON.stringify(config?.params ?? {})}`;
  let read = inFlight.get(key) as Promise<T> | undefined;
  if (!read) {
    read = apiClient.get<ApiEnvelope<T>>(`/wcapi/${path}`, config)
      .then((res) => res.data.data)
      .finally(() => inFlight.delete(key));
    inFlight.set(key, read);
  }
  // Each caller its own copy: some set fields on what they read (record._contact).
  return read.then((data) => structuredClone(data));
}

/** What a model's JSON panel lists: GET /wcapi/<model>/fields/ → json_objects, the model's JSON
 *  objects this viewer may see any part of (core/views/field_rules_view.py). */
export async function getJsonObjects(model_name: string): Promise<string[]> {
  const rules = await wcapiGet<{ json_objects?: string[] }>(`${resolveModelName(model_name)}/fields/`);
  return rules?.json_objects || [];
}

/** Every leaf of a model this viewer may see: what a form's design mode offers to place. */
export async function getViewLeaves(model_name: string): Promise<string[]> {
  const rules = await wcapiGet<{ view?: string[] }>(`${resolveModelName(model_name)}/fields/`);
  return rules?.view || [];
}

async function wcapiPost<T>(path: string, body: any, extraHeaders?: Record<string, string>): Promise<T> {
  const config = extraHeaders ? { headers: extraHeaders } : undefined;
  const res = await apiClient.post<ApiEnvelope<T>>(`/wcapi/${path}`, body, config);
  return res.data.data;
}

/**
 * The REST channel (Bill, 2026-09-24: REST only). The path names the model and the record;
 * the HTTP method names the verb:
 *   POST /wcapi/<model>/ is `new` · PUT /wcapi/<model>/<id>/ saves · DELETE /wcapi/<model>/<id>/
 * `new` (Bill, 2026-09-26) makes the record on the server — defaults and hooks populate it,
 * marked config.is_new — and takes no values; they are the next save.
 */
export function recordPath(model: string, id?: number | string | null): string {
  return id !== undefined && id !== null && id !== '' ? `/wcapi/${model}/${id}/` : `/wcapi/${model}/`;
}

/** Every save is signed here, over the exact text sent (utils/athenaToken): the server counts
 *  unsigned saves and tells Alice. */
async function signed(body: any): Promise<{ headers: Record<string, string> } | undefined> {
  const token = await computeAthenaToken(JSON.stringify(body));
  return token ? { headers: { 'X-Athena-Validated': token } } : undefined;
}

export async function wcapiSave<T>(model: string, body: any, recordId?: number | string): Promise<T> {
  // REST only (2026-09-24): the model and the id are the path; the body is the fields, flat.
  // A save changes a record that exists; a record is made by newRecord / createRecord.
  const id = recordId ?? body?.id;
  if (!id) throw new Error(`Saving ${model} needs its id — make the record with newRecord or createRecord`);
  const res = await apiClient.put<ApiEnvelope<T>>(recordPath(model, id), body, await signed(body));
  windowChannel.send({ type: 'record-saved', model, id: Number(id) });
  return res.data.data;
}

/** `record` is what the caller's role views of it: its `version` is on the answer itself. */
/** `not_published`: the record was made and this person is not shown it until someone publishes it (an item,
 *  for a role other than production or an admin); the server's sentence. Its page is then not opened. */
export type NewRecordResult = { id: number; version?: number | null; record: Record<string, any>; not_published?: string };

/**
 * POST /wcapi/<model>/ — the server makes an empty record (Setting defaults, then the model's
 * hooks, which case on config.is_new) and returns it with its id. It takes no values, only
 * `init`: the fields the model cannot exist without (its NEW_REQUIRES — a BOM line's parent
 * and child items, a line's document) and the underscore signals it declares (`_parent`).
 */
export async function newRecord(model_name: string, init: Record<string, any> = {}): Promise<NewRecordResult> {
  const resolved = resolveModelName(model_name);
  const post = async () => apiClient.post<ApiEnvelope<NewRecordResult>>(recordPath(resolved), init, await signed(init));
  try {
    return (await post()).data.data;
  } catch (err: any) {
    if (await addUnlistedIfAsked(err)) return (await post()).data.data;
    throw err;
  }
}

/** A record with values the caller already holds: `new` (with its `init`), then the values
 * as its next save. */
export async function createRecord(model_name: string, values: Record<string, any>,
                                   init: Record<string, any> = {}) {
  const made = await newRecord(model_name, init);
  if (!values || Object.keys(values).length === 0) return made;
  return saveRecord(model_name, { ...values, id: made.id });
}

// ---------------------------------------------------------------------------
// PJPV schema field metadata — cached in memory for the session
// ---------------------------------------------------------------------------

/**
 * Field metadata from Pydantic schemas (served by /wcapi/_pjpv_fields/).
 * Maps envelope.field → {widget, type, label, precision, ...}
 */
export type PjpvFieldMeta = {
  type: string;
  label: string;
  widget: string;        // 'currency' | 'percent' | 'number' | 'text' | ...
  precision?: number;
  readonly?: boolean;
  description?: string;
  min?: number;
  max?: number;
};

export type PjpvCatalog = Record<string, Record<string, PjpvFieldMeta>>;

let _pjpvCache: PjpvCatalog | null = null;
let _pjpvPromise: Promise<PjpvCatalog> | null = null;

/**
 * Fetch the full PJPV field catalog.  Cached — only one network call per
 * session.  Returns {envelopeName: {fieldName: PjpvFieldMeta}}.
 *
 * The schema endpoint is public (AllowAny) so this works even before login.
 */
export async function getPjpvFieldsCatalog(): Promise<PjpvCatalog> {
  if (_pjpvCache) return _pjpvCache;
  if (_pjpvPromise) return _pjpvPromise;

  _pjpvPromise = (async () => {
    try {
      // System dispatch endpoint — returns raw JSON, not ApiEnvelope
      const res = await apiClient.get('/wcapi/_pjpv_fields/');
      const data = res.data;
      _pjpvCache = data?.envelopes || {};
      return _pjpvCache!;
    } catch {
      console.warn('[PJPV] Schema endpoint unavailable — name-guessing only');
      _pjpvCache = {};
      return _pjpvCache;
    } finally {
      _pjpvPromise = null;
    }
  })();

  return _pjpvPromise;
}

/**
 * Build a flat lookup: "envelope.field" → PjpvFieldMeta from the catalog.
 * Also includes bare field names for top-level matches.
 */
export function flattenPjpvCatalog(catalog: PjpvCatalog): Record<string, PjpvFieldMeta> {
  const flat: Record<string, PjpvFieldMeta> = {};
  for (const [envelope, fields] of Object.entries(catalog)) {
    for (const [field, meta] of Object.entries(fields)) {
      flat[`${envelope}.${field}`] = meta;
      // Bare field name — first writer wins (envelope-qualified takes priority at lookup)
      if (!flat[field]) flat[field] = meta;
    }
  }
  return flat;
}

export async function getModelNames() {
  return wcapiGet<ModelNamesPayload>("_model_list/");
}

/** One model's JSON fields as their Pydantic classes describe them (GET /wcapi/_model_json/).
 *  Definitions only: no record is read. */
export interface ModelJson {
  model: string;
  label: string;
  app: string;
  /** Each field's defaults. */
  example: Record<string, unknown>;
  /** Each field's JSON Schema, as Pydantic writes it. */
  schema: Record<string, JsonSchema>;
  /** JSON fields no class describes, by name. */
  undefined: string[];
  /** How many JSON fields are left out because this login's role does not view them. */
  withheld: number;
  /** The fields that are not JSON, as Django declares them. */
  columns: { name: string; type: string; description: string }[];
}

export interface JsonSchema {
  type?: string;
  description?: string;
  properties?: Record<string, JsonSchema>;
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
}

export async function getModelJson(model: string) {
  return wcapiGet<ModelJson>("_model_json/", { params: { model } });
}

/** Every model this login may view, for the printed reference. */
export async function getEveryModelJson() {
  return (await wcapiGet<{ models: ModelJson[] }>("_model_json/")).models;
}

export async function getModelDetail(model_name: string) {
  const resolved = resolveModelName(model_name);
  return wcapiGet<ModelDetailPayload>("_model_detail/", {
    params: { model_name: resolved },
  });
}

export async function getRecords(
  model_name: string,
  params?: any,
  options?: GetRecordsOptions,
) {
  const resolved = resolveModelName(model_name);
  const normalizedParams = { ...(params || {}) };

  // Standardize list search param to `keyword` for wcapi/get parity with wc3.
  if (normalizedParams.keyword == null) {
    if (
      typeof normalizedParams.search === "string" &&
      normalizedParams.search.trim()
    ) {
      normalizedParams.keyword = normalizedParams.search;
    } else if (
      typeof normalizedParams.q === "string" &&
      normalizedParams.q.trim()
    ) {
      normalizedParams.keyword = normalizedParams.q;
    }
  }

  delete normalizedParams.search;
  delete normalizedParams.q;

  const allowDefaultCompanyCache = options?.cacheExempt === "default-company";
  const headers = allowDefaultCompanyCache
    ? { "x-wcapi-cache-exempt": "default-company" }
    : undefined;
  return wcapiGet<GetListPayload>(`${resolved}/`, {
    params: { ...normalizedParams },
    cache: allowDefaultCompanyCache,
    headers,
  } as any);
}

// ---------------------------------------------------------------------------
// Cached option getters for dropdowns (contact, project)
// These are expensive to fetch and rarely change within a session
// ---------------------------------------------------------------------------

export interface OptionRecord {
  id: string;
  label?: string;
  name?: string;
  intent?: string;
}

type OptionCacheEntry = {
  data: OptionRecord[];
  timestamp: number;
};

const optionCache = new Map<string, OptionCacheEntry>();
const optionInFlight = new Map<string, Promise<OptionRecord[]>>();
const OPTION_CACHE_TTL = 5 * 60 * 1000; // 5 minutes

async function getCachedOptions(
  modelName: string,
  params: Record<string, any>,
  mapFn: (record: any) => OptionRecord,
): Promise<OptionRecord[]> {
  const cacheKey = `${modelName}:${JSON.stringify(params)}`;

  // Check cache validity
  const cached = optionCache.get(cacheKey);
  if (cached && Date.now() - cached.timestamp < OPTION_CACHE_TTL) {
    return cached.data;
  }

  // Return in-flight promise if exists
  if (optionInFlight.has(cacheKey)) {
    return optionInFlight.get(cacheKey)!;
  }

  // Fetch fresh data
  const fetchPromise = (async () => {
    try {
      const response: any = await getRecords(modelName, params);
      const records: any[] =
        response?.results || response?.data || response?.items || [];
      const options = records
        .filter((r: any) => r.id != null)
        .map(mapFn)
        .sort((a, b) =>
          (a.label || a.name || "").localeCompare(b.label || b.name || ""),
        );
      optionCache.set(cacheKey, { data: options, timestamp: Date.now() });
      return options;
    } finally {
      optionInFlight.delete(cacheKey);
    }
  })();

  optionInFlight.set(cacheKey, fetchPromise);
  return fetchPromise;
}

export async function getContactOptions(): Promise<OptionRecord[]> {
  return getCachedOptions(
    "contact",
    { is_active: true, limit: 500 },
    (r: any) => ({
      id: String(r.id),
      label: r.attention || r.name || `Contact #${r.id}`,
    }),
  );
}

export async function getProjectOptions(): Promise<OptionRecord[]> {
  return getCachedOptions(
    "project",
    { is_active: true, limit: 500 },
    (r: any) => ({
      id: String(r.id),
      name: r.name || undefined,
      intent: r.intent || undefined,
    }),
  );
}

/** Cached time items (purpose=time-tracking): what the time sheet and an action's billing offer. */
export async function getTimeBillingItems(): Promise<any[]> {
  const cacheKey = 'item:time-tracking';
  const cached = optionCache.get(cacheKey);
  if (cached && Date.now() - cached.timestamp < OPTION_CACHE_TTL) {
    return cached.data as any;
  }
  const resp: any = await getRecords('item', { purpose: 'time-tracking', kind: 'service', is_active: true, limit: 200 });
  const items = resp?.results || resp?.items || resp?.records || [];
  optionCache.set(cacheKey, { data: items, timestamp: Date.now() });
  return items;
}

/** Clear cache for specific model or all options */
export function clearOptionCache(modelName?: string): void {
  if (modelName) {
    for (const key of optionCache.keys()) {
      if (key.startsWith(`${modelName}:`)) {
        optionCache.delete(key);
      }
    }
  } else {
    optionCache.clear();
  }
}

/** The record asked for does not exist, or this person may not see it (the server answers
 *  both the same way: success with record null). `why` is the server's sentence when there is one to
 *  give: the record is the company's own and nobody has published it yet (`not_published`). */
export class RecordNotFound extends Error {
  constructor(public model: string, public id: number | string, public why?: string) {
    super(why || `${model} ${id} was not found`);
    this.name = 'RecordNotFound';
  }
}

/** One record by id. Throws RecordNotFound rather than hand back an answer with no record:
 *  callers read `res.record || res`, which took the empty answer itself for the record and
 *  opened a blank, saveable form titled "#undefined" (found by the panel sweep, 2026-11-22). */
export async function getRecord(model_name: string, id: number) {
  const resolved = resolveModelName(model_name);
  if (id === undefined || id === null || (id as unknown) === '') throw new RecordNotFound(resolved, String(id));
  const payload = await wcapiGet<GetDetailPayload>(`${resolved}/${id}/`, {
    cache: false,
  } as any);
  if (payload && typeof payload === 'object' && 'record' in payload && (payload as any).record == null) {
    throw new RecordNotFound(resolved, id, (payload as any).not_published || undefined);
  }
  return payload;
}

/** The server's own answer to "would a save of this record by this person be taken" (save.may_edit).
 *  A screen offers its edit controls on this, never on a role name of its own. */
export async function mayEditRecord(model_name: string, id: number): Promise<boolean> {
  return ((await getRecord(model_name, id)) as { may_edit?: boolean }).may_edit === true;
}

// Computed property fields that don't exist as model columns — they cause envelope_invalid
// errors when the backend tries to pack them into config. These are @property methods on
// TransactionBaseModel, not real DB fields. An Email record's `email` is its own column, not the
// computed property (Bill, 2026-10-16). On a contact they are edited in their record's card
// (Bill, 2026-11-03: the card, not typing into the contact), so a contact never sends them.
const NOT_SAVED = ['email', 'phone', 'address_full', 'company_name'];

/** Whether a save of this model carries this field (an edit-in-list cell is locked when not). */
export function savesField(model_name: string, field: string): boolean {
  return !NOT_SAVED.includes(field) || (field === 'email' && resolveModelName(model_name) === 'email');
}

export async function saveRecord(model_name: string, payload: any) {
  const resolved = resolveModelName(model_name);
  // id goes in the path; mode is not a REST concept (PUT and PATCH merge) — neither is sent.
  const { id, ...record } = payload;
  delete record.mode;
  for (const k of NOT_SAVED) {
    if (!savesField(resolved, k)) delete record[k];
  }

  // ── Pre-flight: envelope validation ──
  const envelopeErrors = validateEnvelope(record);
  if (envelopeErrors.length > 0) {
    const messages = envelopeErrors.map(e => `${e.path}: ${e.message}`);
    throw new Error(`Validation failed: ${messages.join('; ')}`);
  }

  // ── Pre-flight: JSON size limits (served by the backend) ──
  await loadJsonLimits();
  const sizeProblems = checkJsonLimits(resolved, record);
  if (sizeProblems.length > 0) {
    throw new Error(describeJsonLimitProblems(sizeProblems));
  }

  // The fields go flat: no `record` wrapper, no model_name, no id, no mode in the body.
  // The door does not unwrap `record` and drops unknown keys, so the wrapped form returned
  // success and saved nothing (Fable bottom-up L5 H-1, 2026-09-25). PUT and PATCH merge.
  const body: any = { ...record };

  // ── Pre-flight: payload size check ──
  const serialized = JSON.stringify(body);
  if (serialized.length > MAX_PAYLOAD_BYTES) {
    throw new Error(
      `Payload too large (${(serialized.length / 1024).toFixed(0)} KB) — ` +
      `maximum ${(MAX_PAYLOAD_BYTES / 1024 / 1024).toFixed(0)} MB`
    );
  }

  try {
    return await wcapiSave<any>(resolved, body, id);
  } catch (err: any) {
    // A value not on its list yet: ask, add it with one click, and save again (Bill,
    // 2026-10-29: support, not police).
    if (await addUnlistedIfAsked(err)) {
      try {
        return await wcapiSave<any>(resolved, body, id);
      } catch (again: any) {
        throw new Error(getBackendErrorMessage(again, "Save failed"));
      }
    }
    throw new Error(getBackendErrorMessage(err, "Save failed"));
  }
}

/** One entry of a model field's list: a value (text or number) and what the dropdown shows. */
export interface ListOption {
  value: string | number;
  label: string;
}

/** POST /wcapi/_selectlist/ — one value joins a model field's list, or the list is replaced
 * ([{value, label}]: rename, remove, reorder). An admin or a superuser changes lists. */
export async function changeSelectList(model: string, field: string,
                                       change: { add: unknown; label?: string } | { options: ListOption[] }) {
  const res = await apiClient.post<ApiEnvelope<{ options: ListOption[] }>>(
    '/wcapi/_selectlist/', { model, field, ...change });
  return res.data.data.options;
}

/** A superuser puts one part of a model's layout (list, form, card, panel, …) back to the code
 * default, by the command on its definition. The old part is kept in the Log (core/layouts). */
export async function resetLayout(model: string, part: string) {
  const found = await getRecords('setting', { parent_model: model, purpose: 'wc:model', limit: 1 });
  const id = found?.results?.[0]?.id;
  if (!id) throw new Error(`${model} has no model definition to reset.`);
  await apiClient.post(`/wcapi/setting/${id}/layout_reset/`, { part });
}

/** A save refused value_not_listed: ask the person, add what they may add, and say whether
 * the save should be tried again. */
async function addUnlistedIfAsked(err: any): Promise<boolean> {
  const error = err?.response?.data?.error;
  if (error?.code !== 'value_not_listed') return false;
  const { model_name: model, unlisted = {}, may_add = {} } = error.details || {};
  const fields = Object.keys(unlisted);
  if (!fields.length || !fields.every((f) => may_add[f])) return false;
  const names = fields.map((f) => `${f} "${unlisted[f]}"`).join(', ');
  if (!window.confirm(`Not on the ${model} list yet: ${names}.\n\nAdd it to the list and save?`)) return false;
  for (const f of fields) await changeSelectList(model, f, { add: unlisted[f] });
  return true;
}

/**
 * Save a document (order, invoice, quote, purchase, workorder) with its lines — the REST
 * save like any other record: PUT /wcapi/<model>/<id>/ or POST /wcapi/<model>/. The lines
 * ride in `lines`; a removed line carries `_delete: true`. Totals are the server's.
 */
export async function saveTransactionWithLines(model_name: string, payload: any) {
  const resolved = resolveModelName(model_name);
  const cleanPayload = transactionBody(payload);
  const { id: docId, ...docFields } = cleanPayload;
  delete docFields.model_name;
  delete docFields.mode;
  const body = docFields;                                   // flat: model and id are the path

  try {
    return await wcapiSave<any>(resolved, body, docId as string | number | undefined);
  } catch (err: any) {
    throw new Error(getBackendErrorMessage(err, "Failed to save transaction"));
  }
}

/** POST /wcapi/<model>/<id>/<command>/ — a door command on one record (complete, expand, journalize).
 *  Returns what the command answered. */
export async function runCommand<T = any>(model_name: string, id: number | string, command: string,
                                          body: Record<string, any> = {}): Promise<T> {
  const res = await apiClient.post<ApiEnvelope<{ result: T }>>(`${recordPath(resolveModelName(model_name), id)}${command}/`, body);
  return res.data.data.result;
}

/** GET /wcapi/<path>/ — a service's own read (an item's cost layers), not the model channel. Never cached. */
export async function readService<T = any>(path: string, params: Record<string, any> = {}): Promise<T> {
  const res = await apiClient.get<ApiEnvelope<T>>(`/wcapi/${path}/`, { params });
  return res.data.data;
}

export async function deleteRecord(model_name: string, id: number) {
  const resolved = resolveModelName(model_name);
  const res = await apiClient.delete<ApiEnvelope<any>>(recordPath(resolved, id));
  windowChannel.send({ type: 'record-deleted', model: resolved, id });
  return res.data.data;
}

/**
 * Search for items by query string (sku, name, description, etc.)
 */
export async function searchItems(
  query: string,
  options?: { limit?: number },
): Promise<GetListPayload> {
  const params: any = {
    keyword: query,
  };
  if (options?.limit) {
    params.limit = options.limit;
  }
  return wcapiGet<GetListPayload>("item/", { params });
}

// Local persistence for field selections per model
const LS_KEY = "adminWorkbench.fieldSelections";
type FieldSelections = Record<string, { list: string[]; detail: string[] }>;

export function loadFieldSelections(): FieldSelections {
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

export function saveFieldSelections(next: FieldSelections) {
  localStorage.setItem(LS_KEY, JSON.stringify(next));
}

export interface DetailFieldSettingRecord {
  id?: number;
  model_name: string;
  purpose: string;
  config: {
    hidden: string[];
    readOnly: string[];
  };
}

export interface SearchPresetRecord {
  id: number;
  name: string;
  role?: string | null;
  model_name: string;
  keyword?: string | null;
  search_fields?: string[] | null;
  filters?: Record<string, any> | null;
  ordering?: string | null;
  pagination?: Record<string, any> | null;
  request_keyword?: string | null;
  request_filters?: Record<string, { field: string; lookup?: string }> | null;
  relative_period?: { field: string; preset: string } | null;
  rules?: any[] | null;
  dt_modified?: number | null;
}

export type SearchPresetInputValue =
  | string
  | number
  | boolean
  | null
  | undefined
  | Array<string | number | boolean>;

export interface RunSearchPresetOptions {
  values?: Record<string, SearchPresetInputValue>;
  params?: Record<string, any>;
  cacheExempt?: GetRecordsOptions["cacheExempt"];
}

function isIsoDateOnly(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value.trim());
}

function normalizePresetRequestValue(
  rawValue: SearchPresetInputValue,
  paramName: string,
  preset?: SearchPresetRecord,
): any {
  const normalized = normalizeSearchPresetValue(rawValue);

  if (typeof normalized !== "string") {
    return normalized;
  }

  const trimmed = normalized.trim();
  if (!trimmed) {
    return trimmed;
  }

  if (trimmed === "true") {
    return true;
  }
  if (trimmed === "false") {
    return false;
  }

  const requestSpec = preset?.request_filters?.[paramName];
  const requestField = requestSpec?.field || paramName;
  const lookup = requestSpec?.lookup || "exact";
  if (requestField.startsWith("dt_") && isIsoDateOnly(trimmed)) {
    const suffix = lookup === "lte" || paramName.toLowerCase().includes("end")
      ? "T23:59:59.999"
      : "T00:00:00.000";
    const timestamp = new Date(`${trimmed}${suffix}`).getTime();
    if (!Number.isNaN(timestamp)) {
      return timestamp;
    }
  }

  return trimmed;
}

function normalizeSearchPresetValue(value: SearchPresetInputValue): any {
  if (Array.isArray(value)) {
    return value.join(",");
  }
  return value;
}

function hasSearchPresetValue(value: SearchPresetInputValue): boolean {
  if (value == null) {
    return false;
  }
  if (Array.isArray(value)) {
    return value.length > 0;
  }
  if (typeof value === "string") {
    return value.trim().length > 0;
  }
  return true;
}

export function buildSearchPresetParams(
  preset: SearchPresetRecord,
  options?: RunSearchPresetOptions,
): Record<string, any> {
  const params = { ...(options?.params || {}) };
  const values = options?.values || {};

  if (preset.id != null) {
    params.saved_search_id ??= preset.id;
  } else if (preset.name) {
    params.saved_search ??= preset.name;
  }

  if (
    preset.request_keyword &&
    params.keyword == null &&
    params.search == null &&
    params.q == null
  ) {
    const keywordValue = values[preset.request_keyword];
    if (hasSearchPresetValue(keywordValue)) {
      params.keyword = normalizeSearchPresetValue(keywordValue);
    }
  }

  if (preset.request_filters) {
    Object.keys(preset.request_filters).forEach((paramName) => {
      if (params[paramName] != null) {
        return;
      }
      const rawValue = values[paramName];
      if (!hasSearchPresetValue(rawValue)) {
        return;
      }
      params[paramName] = normalizePresetRequestValue(
        rawValue,
        paramName,
        preset,
      );
    });
  }

  return params;
}

export async function runSearchPreset(
  model_name: string,
  preset: SearchPresetRecord,
  options?: RunSearchPresetOptions,
): Promise<GetListPayload> {
  const params = buildSearchPresetParams(preset, options);
  return getRecords(model_name, params, {
    cacheExempt: options?.cacheExempt,
  });
}

/**
 * Keep a search on its model, shared by everyone who reads the model (Bill, 2026-10-28: a
 * saved search belongs to no person). It is a Report with purpose search-stored; one per
 * name and model, so saving a name again replaces it.
 */
export async function saveSearch(search: { name: string; target_model: string; filters?: Record<string, any>;
                                           rules?: any[] }): Promise<{ id: number; created: boolean }> {
  try {
    return await wcapiPost<{ id: number; created: boolean }>("_save_search/",
      { ...search, target_model: resolveModelName(search.target_model) });
  } catch (err: any) {
    throw new Error(getBackendErrorMessage(err, 'The search could not be saved'));
  }
}

export async function removeSearch(id: number): Promise<void> {
  try {
    await apiClient.delete("/wcapi/_save_search/", { data: { id } });
  } catch (err: any) {
    throw new Error(getBackendErrorMessage(err, 'The search could not be removed'));
  }
}

export async function getSearchPresets(
  model_name: string,
): Promise<SearchPresetRecord[]> {
  const resolved = resolveModelName(model_name);

  const data = await wcapiGet<{ results: SearchPresetRecord[] }>(
    "_search_presets/",
    { params: { model_name: resolved } },
  );
  return data.results || [];
}

// Module-level cache for detail field settings to prevent duplicate API calls
const detailFieldSettingCache = new Map<
  string,
  DetailFieldSettingRecord | null
>();
const detailFieldSettingInFlight = new Map<
  string,
  Promise<DetailFieldSettingRecord | null>
>();

export async function getDetailFieldSetting(
  model_name: string,
): Promise<DetailFieldSettingRecord | null> {
  // Return cached result if available
  if (detailFieldSettingCache.has(model_name)) {
    return detailFieldSettingCache.get(model_name)!;
  }

  // Return existing in-flight promise if one exists
  if (detailFieldSettingInFlight.has(model_name)) {
    return detailFieldSettingInFlight.get(model_name)!;
  }

  // Create in-flight promise
  const fetchPromise = (async () => {
    try {
      const data = await wcapiGet<GetListPayload>("setting/", {
    params: {
      parent_model: model_name,
          purpose: "detail_field_access",
        },
      });
      const results = data.results || [];
      const result =
        results.length > 0 ? (results[0] as DetailFieldSettingRecord) : null;
      detailFieldSettingCache.set(model_name, result);
      return result;
    } finally {
      detailFieldSettingInFlight.delete(model_name);
    }
  })();

  detailFieldSettingInFlight.set(model_name, fetchPromise);
  return fetchPromise;
}

/** Clear the detail field setting cache (call after saving settings) */
export function clearDetailFieldSettingCache(model_name?: string): void {
  if (model_name) {
    detailFieldSettingCache.delete(model_name);
  } else {
    detailFieldSettingCache.clear();
  }
}


/**
 * Call the /wcapi/_manage/ endpoint to run an administrative action.
 *
 * @param action  - The action name (e.g. "generate_kanban_projects")
 * @param params  - Action-specific parameters
 */
/**
 * Forward a record to WC HQ. The server holds the Athena token and relays it.
 */
export async function submitToWchq(model_name: string, record: Record<string, unknown>) {
  try {
    return await wcapiPost<any>("_wchq_submit/", { model_name, record });
  } catch (err: any) {
    throw new Error(getBackendErrorMessage(err, "WC HQ submit failed"));
  }
}

/** The formats a GL export file comes in (gl_export.REPORT_NAME_MAP). */
export async function getGlExportFormats(): Promise<string[]> {
  return (await wcapiGet<{ available: string[] }>('reports/gl-export/')).available;
}

/** One send's file of GL entries, and the server's Content-Disposition, which names it. */
export async function getGlExportFile(report: string, send: number): Promise<{ file: Blob; disposition?: string }> {
  const res = await apiClient.get('/wcapi/reports/gl-export/', { params: { report, send }, responseType: 'blob' });
  return { file: res.data as Blob, disposition: res.headers?.['content-disposition'] };
}

export async function manageAction(
  action: string,
  params: Record<string, any> = {},
) {
  return wcapiPost<any>("_manage/", { action, params });
}

/**
 * Log a FK ↔ refs.links mismatch to the backend audit log.
 * Fire-and-forget — errors are logged but never thrown.
 */
export async function logRefsMismatch(payload: {
  parent_model: string;
  parent_id: number;
  related_model: string;
  fk_field: string;
  fk_ids: number[];
  refs_ids: number[];
  caller: string;
}) {
  try {
    await apiClient.post("/wcapi/_refs_mismatch/", payload);
  } catch (err) {
    console.warn("[wcapi.logRefsMismatch] Failed to log mismatch:", err);
  }
}

// ---------------------------------------------------------------------------
// Form Library — Andi/Alice is librarian, local checks out on demand
// ---------------------------------------------------------------------------

export interface FormLibraryEntry {
  id: number;
  uuid: string;
  ida: string;
  name: string;
  target_model: string;
  description: string;
  category: string;
  row_count: number;
  field_count: number;
  dt_modified: number;
  version: number;
}

export async function getFormLibrary(modelName: string): Promise<{ forms: FormLibraryEntry[]; total: number; source: string }> {
  const res = await apiClient.get('/wcapi/sync/form-library/', { params: { model: modelName, source: 'library' } });
  const payload = (res.data as any)?.data ?? res.data;
  return { forms: payload?.forms ?? [], total: payload?.total ?? 0, source: payload?.source ?? 'unknown' };
}

export async function checkoutForm(uuid: string, formData: any): Promise<any> {
  const res = await apiClient.post('/wcapi/sync/form-library/checkout/', { uuid, form_data: formData });
  return (res.data as any)?.data ?? res.data;
}

export async function submitFormToLibrary(reportId: number): Promise<any> {
  const res = await apiClient.post('/wcapi/sync/form-library/submit/', { report_id: reportId });
  return (res.data as any)?.data ?? res.data;
}

export async function restoreFormFromLibrary(reportId: number): Promise<any> {
  const res = await apiClient.post('/wcapi/sync/form-library/restore/', { report_id: reportId });
  return (res.data as any)?.data ?? res.data;
}
