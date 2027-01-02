/**
 * JsonSchemaTree — a model's fields, and its JSON fields leaf by leaf, with click-to-copy dot-paths.
 * The databrowser shows it on a shift-click of the model name.
 *
 * The shapes are the server's: its Pydantic classes, as Pydantic writes them (GET /wcapi/_model_json/).
 */
import React, { useState } from 'react';
import type { JsonSchema } from '@/api/wcapi';
import { useModelJson } from '@/hooks/useModelJson';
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

/** `says`: what the model says the whole field is for, before what its class says of itself. */
const SchemaNode: React.FC<{ name: string; path: string; node: JsonSchema; defs: Defs; depth: number; says?: string; onCopy: (path: string) => void }> =
  ({ name, path, node, defs, depth, says, onCopy }) => {
    const shape = shapeOf(node, defs);
    const description = says || shape.description;
    const under = Object.entries(shape.children);
    if (!under.length) return <Leaf name={name} path={path} type={shape.type} description={description} onCopy={onCopy} />;
    return (
      <Branch name={name} type={shape.type} description={description} startOpen={depth < 2}>
        {() => under.map(([key, child]) => (
          <SchemaNode key={key} name={key} path={`${path}.${key}`} node={child} defs={shape.defs} depth={depth + 1} onCopy={onCopy} />
        ))}
      </Branch>
    );
  };

/** One model's tree, read from the server by its name. */
export const JsonSchemaTree: React.FC<{ modelName: string }> = ({ modelName }) => {
  const { found, error } = useModelJson(modelName);
  const [copied, setCopied] = useState('');
  const copy = (path: string) => {
    navigator.clipboard?.writeText(path);
    setCopied(path);
    setTimeout(() => setCopied(''), 1500);
  };
  if (error) return <div className="jst-error" role="alert">{modelName} did not load: {error}</div>;
  if (!found) return <div className="jst-note">Loading {modelName}...</div>;
  return (
    <div className="jst">
      <div className="jst-title">{found.label}</div>
      <div className="jst-note">Click a leaf to copy its path.</div>
      {copied && <div className="jst-copied">Copied: {copied}</div>}
      <Branch name="columns" startOpen>
        {() => found.columns.map((c) => <Leaf key={c.name} name={c.name} path={c.name} type={c.type} description={c.description} onCopy={copy} />)}
      </Branch>
      {Object.entries(found.schema).map(([field, node]) => (
        <SchemaNode key={field} name={field} path={field} node={node} defs={node.$defs || {}} depth={0} says={found.help[field]} onCopy={copy} />
      ))}
      {found.withheld > 0 && <div className="jst-note">JSON fields left out because your role does not view them: {found.withheld}</div>}
      {found.undefined.map((field) => (
        <Leaf key={field} name={field} path={field} type="JSON, no definition" description={found.help[field]} onCopy={copy} />
      ))}
    </div>
  );
};
