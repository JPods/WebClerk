/* WhereUsed: panelRegistry 'adjustment' (workorder layout.form.adjustment) | WhoCreated: Bill+Claude */
/**
 * AdjustmentPanel — an inventory adjustment's lines, what they do in dollars by account, and Complete (Bill, Q847).
 *
 * A thin renderer: the columns come from the layout Setting (config.columns, config.preview), the edits go into the
 * form's own save, and every figure in the preview is the server's (workorder~adjustment_preview, which is Complete
 * rolled back). It is a component of its own because no other panel edits lines of an item, quantity and cost with no
 * price, and none runs a command whose answer must be handed to the next one (the preview's stamp, to Complete).
 */
import { useEffect, useState } from 'react';
import { useDispatch } from 'react-redux';
import { runCommand, searchItems } from '@/api/wcapi';
import type { PanelContext } from '@/components/common/panelRegistry';
import { nestedWrite, refusalMessage } from '@/hooks/useRecordForm';
import { showToast } from '@/store/slices/toastSlice';

interface Column { path: string; label?: string; type?: string; group?: string; edit?: boolean }
interface Preview {
  accounts: Record<string, string | number>[]; debits: number; credits: number;
  missing: string[]; stamp: string; may_post: boolean;
}

const cell: React.CSSProperties = { padding: '3px 6px', borderBottom: '1px solid var(--db-border)' };
const right: React.CSSProperties = { ...cell, textAlign: 'right', fontVariantNumeric: 'tabular-nums' };
const button = 'rounded border px-2 py-1 text-xs disabled:opacity-40';
const read = (line: any, path: string) => path.split('.').reduce((v, k) => v?.[k], line);
const label = (c: Column) => c.label ?? c.path.split('.').pop();
const isFigure = (c: Column) => c.type === 'number';

export default function AdjustmentPanel({ ctx }: { ctx: PanelContext }) {
  const { data, recordId, isEditing, onFieldChange, onRefresh, sectionConfig } = ctx;
  // Preview and Complete read the saved record, so they wait for unsaved edits, not for the form to leave edit:
  // with detail.auto_edit (the default) the form is in edit again after every save.
  const unsaved = ctx.hasChanges === true;
  const columns = (sectionConfig?.columns as Column[]) || [];
  const shown = (sectionConfig?.preview as string[]) || [];
  const dispatch = useDispatch();
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [found, setFound] = useState<any[]>([]);
  const [words, setWords] = useState('');

  const lines: any[] = data?.lines || [];
  const standing = lines.filter((l) => !l._removed);
  const done = data?.status === 'complete';
  // What was previewed is the record as it was saved then: a save moves its version.
  useEffect(() => { setPreview(null); }, [data?.version]);

  const say = (message: string, type: 'success' | 'error') => { dispatch(showToast({ message, type })); };
  const change = (line: any, path: string, value: unknown) =>
    onFieldChange('lines', lines.map((l) => (l === line ? { ...nestedWrite(l, path, value), _dirty: true } : l)));
  const remove = (line: any) => onFieldChange('lines', line._new
    ? lines.filter((l) => l !== line) : lines.map((l) => (l === line ? { ...l, _removed: true } : l)));
  const add = (item: any) => {
    setFound([]);
    setWords('');
    if (standing.some((l) => (l.item?.item_id ?? l.item_fk_id) === item.id)) {
      say(`${item.ida || item.name} is already on a line.`, 'error');
      return;
    }
    onFieldChange('lines', [...lines, {
      id: Math.min(0, ...lines.map((l) => Number(l.id) || 0)) - 1, _new: true, _dirty: true, line_type: 'restate',
      item: { item_id: item.id, ida_item: item.ida, description: item.name }, adjustment: {},
    }]);
  };
  const find = async () => {
    if (!words.trim()) return;
    try {
      const answer: any = await searchItems(words.trim(), { limit: 12 });
      setFound(answer?.results || []);
      if (!answer?.results?.length) say(`No item found for "${words.trim()}".`, 'error');
    } catch (e) { say(refusalMessage(e), 'error'); }
  };

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    try { await work(); } catch (e) { setPreview(null); say(refusalMessage(e), 'error'); }
    setBusy(false);
  };
  const look = () => run(async () => setPreview(await runCommand<Preview>('workorder', recordId, 'adjustment_preview')));
  const complete = () => run(async () => {
    if (!preview || !window.confirm('Complete this adjustment? The stock moves and the entry shown is made. To change it after, make another adjustment.')) return;
    const answer = await runCommand('workorder', recordId, 'complete', { stamp: preview.stamp });
    say(answer?.adjustment?.posted ? 'Complete: the stock moved and the entry is posted.'
      : 'Complete: the stock moved. The entry waits for accounting to journalize it.', 'success');
    onRefresh();
  });

  return (
    <div className="space-y-2" data-wc="adjustment-panel" style={{ fontSize: 13 }}>
      <table style={{ width: '100%', borderCollapse: 'collapse' }}>
        <thead className="db-text-dim text-xs">
          {columns.some((c) => c.group) && (
            <tr>
              {columns.map((c, i) => (c.group && columns[i - 1]?.group === c.group ? null : (
                <th key={c.path} style={{ ...cell, textAlign: 'center' }}
                  colSpan={c.group ? columns.filter((x) => x.group === c.group).length : 1}>{c.group || ''}</th>
              )))}
              <th style={cell} />
            </tr>
          )}
          <tr>
            {columns.map((c) => <th key={c.path} style={isFigure(c) ? right : { ...cell, textAlign: 'left' }}>{label(c)}</th>)}
            <th style={cell} />
          </tr>
        </thead>
        <tbody>
          {standing.map((line) => (
            <tr key={line.id}>
              {columns.map((c) => {
                const value = read(line, c.path) ?? '';
                return (
                  <td key={c.path} style={isFigure(c) ? right : cell}>
                    {isEditing && c.edit && !done ? (
                      <input type={isFigure(c) ? 'number' : 'text'} step="any" value={value} data-field-path={c.path}
                        aria-label={`${label(c)} ${line.item?.ida_item ?? ''}`}
                        className={isFigure(c) ? 'w-24 text-right' : 'w-full'}
                        onChange={(e) => change(line, c.path, e.target.value === '' && isFigure(c) ? null : e.target.value)} />
                    ) : String(value)}
                  </td>
                );
              })}
              <td style={cell}>
                {isEditing && !done && <button type="button" className={button} title="Remove this line" onClick={() => remove(line)}>×</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {isEditing && !done && (
        <div className="relative" style={{ maxWidth: 420 }}>
          <input className="w-full" placeholder="Add an item: type, then Enter" value={words}
            onChange={(e) => setWords(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void find(); }} />
          {found.length > 0 && (
            <div className="absolute z-10 w-full rounded shadow" style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border)' }}>
              {found.map((item) => (
                <button type="button" key={item.id} className="block w-full px-2 py-1 text-left" onClick={() => add(item)}>
                  {[item.ida, item.name].filter(Boolean).join(' — ')}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {!done && (
        <div className="flex items-center gap-2 no-print">
          <button type="button" className={button} disabled={busy || unsaved || !standing.length} onClick={look}>Preview</button>
          <button type="button" className={button} disabled={busy || unsaved || !preview || preview.missing.length > 0} onClick={complete}>Complete</button>
          {unsaved && <span className="text-xs db-text-dim">Save, then preview. Nothing moves until Complete.</span>}
        </div>
      )}

      {preview && (
        <div data-wc="adjustment-preview">
          {preview.missing.map((why) => <p key={why} className="text-xs text-amber-700 dark:text-amber-400">{why}</p>)}
          {preview.accounts.length === 0 && <p className="text-xs db-text-dim">No dollars change.</p>}
          {preview.accounts.length > 0 && (
            <table style={{ borderCollapse: 'collapse' }}>
              <thead className="db-text-dim text-xs">
                <tr>{shown.map((k) => <th key={k} style={typeof preview.accounts[0][k] === 'number' ? right : { ...cell, textAlign: 'left' }}>{k}</th>)}</tr>
              </thead>
              <tbody>
                {preview.accounts.map((row) => (
                  <tr key={row.account}>
                    {shown.map((k) => (typeof row[k] === 'number'
                      ? <td key={k} style={right}>{row[k] ? (row[k] as number).toFixed(2) : ''}</td>
                      : <td key={k} style={cell}>{row[k]}</td>))}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {!preview.may_post && <p className="text-xs db-text-dim">When you complete it the stock moves, and the entry waits for accounting to journalize it.</p>}
        </div>
      )}
    </div>
  );
}
