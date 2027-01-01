/**
 * JsonSchemaTree — a model's fields, and its JSON fields leaf by leaf, with click-to-copy dot-paths.
 *   1. Inline popup (shift-click model name in DataBrowser)
 *   2. Printable reference (/json-schema)
 *
 * The shapes are the server's: its Pydantic classes, as Pydantic writes them (GET /wcapi/_model_json/).
 */
import React, { useEffect, useState } from 'react';
import { getModelJson, refusedFrom, type JsonSchema, type ModelJson } from '@/api/wcapi';
import './JsonSchemaTree.css';

type Defs = Record<string, JsonSchema>;

/** One place in a JSON Schema: what it is called, what it says of itself, and what is under it. */
interface Shape { type: string; description: string; children: Record<string, JsonSchema>; defs: Defs }

/** Follows $ref, and "X or null" to X. A list of objects has its object's fields under its own path, as the field
 *  paths are written everywhere (lines.quantity.ordered). */
export function shapeOf(node: JsonSchema, defs: Defs): Shape {
  const described = (shape: Shape): Shape => ({ ...shape, description: node.description || shape.description });
  if (node.$ref) return described(shapeOf(defs[node.$ref.replace('#/$defs/', '')], defs));
  if (node.anyOf) {
    const some = node.anyOf.filter((n) => n.type !== 'null').map((n) => shapeOf(n, defs));
    if (some.length === 1) return described(some[0]);
    return { type: some.map((s) => s.type).join(' or '), description: node.description || '', children: {}, defs };
  }
  if (node.type === 'array' && node.items) {
    const item = shapeOf(node.items, defs);
    return described({ ...item, type: item.type === 'any' ? 'array' : `array of ${item.type}` });
  }
  return { type: node.type || 'any', description: node.description || '', children: node.properties || {}, defs };
}

interface RowProps { name: string; path: string; type: string; description?: string; onCopy: (path: string) => void }

const Leaf: React.FC<RowProps> = ({ name, path, type, description, onCopy }) => (
  <div className="jst-row" onClick={() => onCopy(path)} title={`Click to copy: ${path}`}>
    <span className="jst-mark">·</span>
    <span>{name}</span>
    <span className={`jst-type jst-type--${type.split(' ')[0]}`}>{type}</span>
    {description && <span className="jst-says">— {description.split('\n')[0]}</span>}
    <span className="jst-path">{path}</span>
  </div>
);

const Branch: React.FC<{ name: string; type?: string; description?: string; startOpen: boolean; children: () => React.ReactNode }> =
  ({ name, type, description, startOpen, children }) => {
    const [open, setOpen] = useState(startOpen);
    return (
      <div>
        <div className="jst-row" onClick={() => setOpen(!open)} title="Click to expand">
          <span className="jst-mark">{open ? '▾' : '▸'}</span>
          <span className="jst-branch">{name}</span>
          {type && <span className="jst-type">{type}</span>}
          {description && <span className="jst-says">— {description.split('\n')[0]}</span>}
        </div>
        {open && <div className="jst-under">{children()}</div>}
      </div>
    );
  };

const SchemaNode: React.FC<{ name: string; path: string; node: JsonSchema; defs: Defs; depth: number; onCopy: (path: string) => void }> =
  ({ name, path, node, defs, depth, onCopy }) => {
    const shape = shapeOf(node, defs);
    const under = Object.entries(shape.children);
    if (!under.length) return <Leaf name={name} path={path} type={shape.type} description={shape.description} onCopy={onCopy} />;
    return (
      <Branch name={name} type={shape.type} description={shape.description} startOpen={depth < 2}>
        {() => under.map(([key, child]) => (
          <SchemaNode key={key} name={key} path={`${path}.${key}`} node={child} defs={shape.defs} depth={depth + 1} onCopy={onCopy} />
        ))}
      </Branch>
    );
  };

/** One model's tree, from its definition. */
export const ModelJsonTree: React.FC<{ found: ModelJson; printMode?: boolean }> = ({ found, printMode = false }) => {
  const [copied, setCopied] = useState('');
  const copy = (path: string) => {
    navigator.clipboard?.writeText(path);
    setCopied(path);
    setTimeout(() => setCopied(''), 1500);
  };
  return (
    <div className={printMode ? 'jst' : 'jst jst--inline'}>
      <div className="jst-title">{found.label}</div>
      <div className="jst-note">
        {printMode ? 'Field paths — use these in field references.' : 'Click a leaf to copy its path.'}
      </div>
      {copied && !printMode && <div className="jst-copied">Copied: {copied}</div>}
      <Branch name="columns" startOpen>
        {() => found.columns.map((c) => <Leaf key={c.name} name={c.name} path={c.name} type={c.type} description={c.description} onCopy={copy} />)}
      </Branch>
      {Object.entries(found.schema).map(([field, node]) => (
        <SchemaNode key={field} name={field} path={field} node={node} defs={node.$defs || {}} depth={0} onCopy={copy} />
      ))}
      {found.withheld > 0 && <div className="jst-note">JSON fields left out because your role does not view them: {found.withheld}</div>}
      {found.undefined.map((field) => (
        <Leaf key={field} name={field} path={field} type="JSON, no definition" onCopy={copy} />
      ))}
    </div>
  );
};

/** One model's tree, read from the server by its name. */
export const JsonSchemaTree: React.FC<{ modelName: string }> = ({ modelName }) => {
  const [answer, setAnswer] = useState<{ of: string; found?: ModelJson; error?: string } | null>(null);
  useEffect(() => {
    let current = true;
    getModelJson(modelName).then(
      (found) => { if (current) setAnswer({ of: modelName, found }); },
      (e) => { if (current) setAnswer({ of: modelName, error: refusedFrom(e).message }); });
    return () => { current = false; };
  }, [modelName]);

  if (answer?.of !== modelName) return <div className="jst-note">Loading {modelName}...</div>;
  if (!answer.found) return <div className="jst-error" role="alert">{modelName} did not load: {answer.error}</div>;
  return <ModelJsonTree found={answer.found} />;
};
