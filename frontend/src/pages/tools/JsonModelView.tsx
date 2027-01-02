/**
 * JsonModelView — a model's JSON definition on the left, a record's values on the right, in the same order (Bill,
 * 2027-01-01: "choose a model and display it in the left-side and a record value on the right side. No saving.").
 *
 * Read only. The record comes through the ordinary GET, so the login's role decides what it holds; its values live in
 * this component alone and go with it.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { getRecord, getRecords, refusedFrom, type JsonSchema, type ModelJson } from '@/api/wcapi';
import { shapeOf } from '@/components/widgets/JsonSchemaTree';
import { JsonTree, type JsonTreeProps } from '@/components/widgets/JsonTreeWidget';
import { idaAndTitle, LookupWidget } from '@/components/widgets/LookupWidget';
import { useModelJson } from '@/hooks/useModelJson';
import '@/components/fields/fields.css';

type Values = Record<string, unknown>;

/** The record's JSON fields with their keys in the definition's order, at every level; then what the definition does
 *  not name, whose paths are `extra`. */
export function inDefinedOrder(record: Values, found: ModelJson): { values: Values; extra: string[] } {
  const extra = new Set<string>();
  const order = (value: unknown, node: JsonSchema, defs: Record<string, JsonSchema>, path: string): unknown => {
    const shape = shapeOf(node, defs);
    const named = Object.keys(shape.children);
    const one = (v: unknown): unknown => {
      if (Array.isArray(v)) return v.map(one);
      if (!named.length || v === null || typeof v !== 'object') return v;
      const own = v as Values;
      const unnamed = Object.keys(own).filter((k) => !(k in shape.children));
      unnamed.forEach((k) => extra.add(`${path}.${k}`));
      return Object.fromEntries([
        ...named.filter((k) => k in own).map((k) => [k, order(own[k], shape.children[k], shape.defs, `${path}.${k}`)]),
        ...unnamed.map((k) => [k, own[k]]),
      ]);
    };
    return one(value);
  };
  const values = Object.fromEntries([
    ...Object.entries(found.schema).filter(([k]) => k in record).map(([k, node]) => [k, order(record[k], node, node.$defs || {}, k)]),
    ...found.undefined.filter((k) => k in record).map((k) => [k, record[k]]),
  ]);
  return { values, extra: [...extra] };
}

/** What the definition says of the field at a path: in the Example and the record by the field's own path, in the Schema
 *  by the path through the JSON Schema. A list's position names no field: what is in it is the list's item class.
 *  Only the field's own words, never its class's. */
export function explainer(found: ModelJson, view: 'example' | 'schema') {
  type Path = (string | number)[];
  if (view === 'schema') {
    return (path: Path): string => {
      if (path.length === 1) return found.help[path[0]] || '';
      if (path[path.length - 2] !== 'properties') return '';
      // ".properties" names fields only where it is the schema's own word, not a field that is called properties.
      let node: unknown = found.schema;
      let names = true;                              // the keys here are names, not the schema's words
      for (const key of path.slice(0, -1)) {
        node = (node as Record<string | number, unknown> | undefined)?.[key];
        names = !names && (key === 'properties' || key === '$defs');
      }
      return (names && (node as Record<string, JsonSchema> | undefined)?.[path[path.length - 1]]?.description) || '';
    };
  }
  return (path: Path): string => {
    if (typeof path[path.length - 1] === 'number') return '';
    const [field, ...under] = path.filter((key) => typeof key === 'string') as string[];
    if (!under.length) return found.help[field] || '';
    let node = found.schema[field];
    let defs = node?.$defs || {};
    for (const key of under) {
      if (!node) return '';
      const shape = shapeOf(node, defs);
      node = shape.children[key];
      defs = shape.defs;
    }
    return node?.description || '';
  };
}

const THEME = {
  text: 'var(--jt-text)', textMuted: 'var(--jt-text-muted)', border: 'var(--jt-border)',
  surfaceAlt: 'var(--jt-surface-alt)', inputBg: 'var(--jt-input-bg)',
};

/** Field names worth a note, as a count that opens to the names. */
const Names = ({ label, names }: { label: string; names: string[] }) => (names.length
  ? <details><summary>{label}: {names.length}</summary>{names.join(', ')}</details> : null);

/** One side: its name, a Copy of all of it, and the tree, which only opens and closes, the other side with it. */
function Side({ title, note, data, openPaths, explain, children }: {
  title: string; note?: ReactNode; data?: Values; openPaths: JsonTreeProps['openPaths']; explain?: JsonTreeProps['explain']; children?: ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard.writeText(JSON.stringify(data, null, 2));
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <section className="jt-side" aria-label={title}>
      <div className="jt-pane-label jt-side-label">
        <span>{title}</span>
        {data && <button className="jt-btn" onClick={copy}>{copied ? 'Copied!' : 'Copy'}</button>}
      </div>
      <div className="jt-side-note">{note}</div>
      <div className="jt-tree-body">
        {data ? <JsonTree data={data} readOnly openPaths={openPaths} maxDepth={40} maxHeight="none" theme={THEME} explain={explain} /> : children}
      </div>
    </section>
  );
}

export interface ShownRecord { values: Values; fileName: string }

interface Props {
  model: string;
  /** The record the address names; null for the newest. */
  id: string | null;
  /** What the page's Copy and Save take: the record on the right, or null. */
  onShown: (shown: ShownRecord | null) => void;
  /** The newest record, shown because the address named none. */
  onFound: (id: number) => void;
  onPick: (id: number) => void;
  onLeave: () => void;
}

interface Read { of: string; record?: Values; none?: boolean; error?: string }

export function JsonModelView({ model, id, onShown, onFound, onPick, onLeave }: Props) {
  const { found, error } = useModelJson(model);
  const [view, setView] = useState<'example' | 'schema'>('example');
  const [read, setRead] = useState<Read>({ of: '' });
  const openPaths = useState(() => new Set<string>());
  const closeAll = openPaths[1];
  const [explainView, explainRecord] = useMemo(() => (found ? [explainer(found, view), explainer(found, 'example')] : []), [found, view]);
  useEffect(() => { closeAll(new Set()); }, [model, closeAll]);
  const shown = useRef('');                         // the newest record, already read when the address takes its id
  const tell = useRef(onFound);
  useEffect(() => { tell.current = onFound; });

  useEffect(() => {
    if (id && shown.current === `${model}/${id}`) return;
    let current = true;
    const answer = (said: Omit<Read, 'of'>) => { if (current) setRead({ of: model, ...said }); };
    const readIt = async () => {
      if (id && !/^\d+$/.test(id)) { answer({ error: `"${id}" is not a record's id.` }); return; }
      try {
        const wanted = id ?? ((await getRecords(model, { ordering: '-id', limit: 1 })) as { results?: { id: number }[] }).results?.[0]?.id;
        if (wanted === undefined) { answer({ none: true }); return; }
        const { record } = await getRecord(model, Number(wanted)) as { record: Values };
        if (!current) return;
        shown.current = `${model}/${wanted}`;
        answer({ record });
        if (!id) tell.current(Number(wanted));
      } catch (e) {
        answer({ error: refusedFrom(e).message });
      }
    };
    shown.current = '';
    setRead({ of: '' });
    void readIt();
    return () => { current = false; };
  }, [model, id]);

  const { record, none, error: refused } = read.of === model ? read : {} as Read;
  const ordered = useMemo(() => (record && found ? inDefinedOrder(record, found) : null), [record, found]);
  useEffect(() => {
    onShown(ordered && record ? { values: ordered.values, fileName: `${model}-${record.ida || record.id}.json` } : null);
    return () => onShown(null);
  }, [ordered, record, model, onShown]);

  return (
    <>
      <div className="jt-toolbar">
        <div className="jt-record-lookup">
          <LookupWidget key={model} name="record" model={model} value={record ?? null} mayAdd={false} byIda className="jt-record-input"
            onChange={(picked) => { if (picked) onPick(Number(picked)); }} />
        </div>
        <span className="jt-toolbar-divider" />
        {(['example', 'schema'] as const).map((v) => (
          <button key={v} className={`jt-btn ${view === v ? 'jt-btn--primary' : ''}`} aria-pressed={view === v}
            title={v === 'example' ? 'A blank record of defaults' : 'The types and descriptions'} onClick={() => setView(v)}>
            {v === 'example' ? 'Example' : 'Schema'}
          </button>
        ))}
        <span className="jt-toolbar-divider" />
        <button className="jt-btn" onClick={onLeave} title="Back to the editor, with what was in it">No model</button>
      </div>
      <div className="jt-compare">
        <Side key={`${model}/${view}`} title={`${model} — ${view}`} data={found?.[view]} openPaths={openPaths} explain={explainView}
          note={found && <>
            <Names label="No definition" names={found.undefined} />
            {found.withheld > 0 && <div>Left out, your role does not view them: {found.withheld}</div>}
          </>}>
          {error ? <div className="jt-tree-empty" role="alert">{model} did not load: {error}</div> : <div className="jt-tree-empty">Loading...</div>}
        </Side>
        <Side key={`record/${model}/${record?.id}`} data={ordered?.values} openPaths={openPaths} explain={explainRecord}
          title={record ? `${idaAndTitle(record)} (id ${record.id})` : 'Record'}
          note={ordered && <Names label="Not in the definition" names={ordered.extra} />}>
          {refused ? <div className="jt-tree-empty" role="alert">The record did not load: {refused}</div>
            : none ? <div className="jt-tree-empty">There are no {model} records.</div>
            : record && error ? <div className="jt-tree-empty">Its values are shown in the definition's order, which did not load.</div>
            : <div className="jt-tree-empty">Loading...</div>}
        </Side>
      </div>
    </>
  );
}
