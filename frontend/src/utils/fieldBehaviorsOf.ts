/**
 * fieldBehaviorsOf — a model's field behaviors as the screen reads them, from its wc:model Setting.
 *
 * One option source: config.selectlists (Bill, 2026-11-03: "my norm phrase is selectlists").
 * A field named there is a select with exactly those options, whatever config.behaviors says.
 * Every reader of behaviors goes through here — DataBrowser, the transaction form, the dynamic
 * detail and the list config once each read config.behaviors on their own, and only one of them
 * folded the selectlists in, so a cash showed status "active" for a completed one (readme 104).
 */
export function fieldBehaviorsOf(config: any): Record<string, any> {
  const behaviors: Record<string, any> = { ...((config && config.behaviors) || {}) };
  const selectlists = config && config.selectlists;
  if (selectlists && typeof selectlists === 'object') {
    for (const [field, opts] of Object.entries(selectlists)) {
      if (Array.isArray(opts) && opts.length > 0) {
        behaviors[field] = { ...(behaviors[field] || {}), type: 'select', options: opts };
      }
    }
  }
  return behaviors;
}

/** One entry of a list: the value stored, and the label a person reads (Bill, 2026-12-20, Q437). */
export interface SelectOption { value: string; label: string }

const optionOf = (o: any): SelectOption => {
  const value = String(typeof o === 'object' && o !== null ? o.value : o);
  return { value, label: (typeof o === 'object' && o?.label) || value };
};

/** The entries a select field offers, from its behavior (the model's list folded in above);
 *  undefined when the field is not a select. A layout field names no options of its own
 *  for status (readme 105: the list is the model's, not the layout's). An entry with no label
 *  shows its value. Values are always strings: some lists hold numbers (an Action's priority). */
export function selectOptionsOf(behavior: any): SelectOption[] | undefined {
  return behavior?.type === 'select' && Array.isArray(behavior.options) ? behavior.options.map(optionOf) : undefined;
}

/** What a stored value reads as: its entry's label. A value the list does not have shows as stored, so
 *  nothing is hidden. Several values (a comma list, as SelectWidget keeps them) each show theirs. */
export function labelOfValue(options: readonly unknown[] | undefined, value: unknown): string {
  if (value == null) return '';
  const stored = String(value);
  const entries = (options ?? []).map(optionOf);
  const find = (v: string) => entries.find((o) => o.value === v)?.label;
  return find(stored) ?? stored.split(',').map((v) => find(v.trim()) ?? v.trim()).join(', ');
}
