/**
 * formOfRecord — the form of its model's definition a record opens in (config.layout.form.<name>).
 *
 * An inventory adjustment is a count workorder with a form of its own. The record says it is one: by its restate
 * lines, or, before it has a line, by the mark it was started with (config.adjustment, the reason and account its
 * lines take). Every other record has its model's default form. DbForm and WorkOrderWindow both ask here, so an
 * adjustment opens in the same form in the list's pane, at its own address and after a reload.
 */
export const formOfRecord = (modelName: string, record: any): string | undefined => {
  if (modelName !== 'workorder' || record?.kind !== 'count') return undefined;
  const lines: any[] = record.lines || [];
  const marked = !!record.config?.adjustment && typeof record.config.adjustment === 'object';
  return lines.some((l) => l.line_type === 'restate') || (!lines.length && marked) ? 'adjustment' : undefined;
};
