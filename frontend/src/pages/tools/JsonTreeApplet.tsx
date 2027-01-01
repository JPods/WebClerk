/**
 * JSON Tree — free public JSON editor at webclerk.com/json-tree
 *
 * Paste JSON, explore as a tree, edit inline, format, validate, minify.
 * No login required. What is typed or loaded here never leaves the browser.
 * Side-by-side: code editor (left) + tree view (right).
 *
 * For staff (routes/openPages) it is a tab of the app, and a Model list shows any model's JSON as its Pydantic
 * classes describe it: an Example of defaults to copy, or the Schema. Definitions only; no record is read or saved.
 */
import React, { useState, useCallback, useEffect, useRef } from 'react';
import { useDispatch } from 'react-redux';
import { getModelJson, getModelNames, refusedFrom, type ModelJson } from '@/api/wcapi';
import { JsonTree } from '@/components/widgets/JsonTreeWidget';
import { ModelPicker } from '@/components/widgets/ModelPicker';
import { useWindowManagerSafe } from '@/context/WindowManagerContext';
import { useWindowPath } from '@/context/WindowPathContext';
import { inStaffApp } from '@/routes/openPages';
import { useAppSelector } from '@/store/hooks';
import { showToast } from '@/store/slices/toastSlice';
import { getUI } from '@/utils/contactUI';
import { registerToastAction } from '@/utils/toastActions';
import './JsonTreeApplet.css';

// ── Stats ────────────────────────────────────────────────────────────

function jsonStats(data: any): { keys: number; depth: number; arrays: number; size: string } {
  let keys = 0, depth = 0, arrays = 0;
  const walk = (v: any, d: number) => {
    if (d > depth) depth = d;
    if (v === null || typeof v !== 'object') return;
    if (Array.isArray(v)) { arrays++; v.forEach(item => walk(item, d + 1)); }
    else { const ks = Object.keys(v); keys += ks.length; ks.forEach(k => walk(v[k], d + 1)); }
  };
  walk(data, 0);
  const bytes = new Blob([JSON.stringify(data)]).size;
  const size = bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
  return { keys, depth, arrays, size };
}

// ── Sample data ──────────────────────────────────────────────────────

const SAMPLE = {
  name: "WebClerk JSON Tree",
  version: "1.0",
  description: "Free JSON editor. Paste, explore, edit, format, validate.",
  features: ["tree view", "inline editing", "format", "minify", "validate", "dark mode"],
  example: {
    user: { id: 42, name: "Alice", active: true, roles: ["admin", "editor"] },
    settings: { theme: "dark", language: "en", notifications: { email: true, sms: false } },
    tags: ["open-source", "free", "no-login"],
  },
  links: { website: "webclerk.com", source: "bottom-up, locally governed" },
};

const SAMPLE_TEXT = JSON.stringify(SAMPLE, null, 2);
type ModelView = 'example' | 'schema';

export default function JsonTreeApplet() {
  const staff = useAppSelector((s) => inStaffApp(s.auth));
  const dispatch = useDispatch();
  const [code, setCode] = useState(SAMPLE_TEXT);
  const [data, setData] = useState<any>(SAMPLE);
  const [error, setError] = useState('');
  const [dark, setDark] = useState(() => (staff
    ? getUI<string>('theme.active', 'dark') === 'dark'
    : window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false));
  const [splitPct, setSplitPct] = useState(45);
  const [copied, setCopied] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [filePath, setFilePath] = useState('');
  const codeRef = useRef<HTMLTextAreaElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Sync code → tree
  const parseCode = useCallback((text: string) => {
    setCode(text);
    try {
      const parsed = JSON.parse(text);
      setData(parsed);
      setError('');
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  // Sync tree → code
  const handleTreeChange = useCallback((newData: any) => {
    setData(newData);
    setCode(JSON.stringify(newData, null, 2));
    setError('');
  }, []);

  // The title bar's Theme sets this page too; its own button changes this page alone.
  useEffect(() => {
    if (!staff) return;
    const follow = (e: Event) => setDark((e as CustomEvent).detail.mode === 'dark');
    window.addEventListener('wc3-zone-theme-changed', follow);
    return () => window.removeEventListener('wc3-zone-theme-changed', follow);
  }, [staff]);

  // ── A model's JSON (staff) ──
  const [picking, setPicking] = useState(false);
  const [modelNames, setModelNames] = useState<string[] | null>(null);
  const [model, setModel] = useState<ModelJson | null>(null);
  const [view, setView] = useState<ModelView>('example');
  const [modelError, setModelError] = useState('');
  const provided = useRef(SAMPLE_TEXT);                     // the text this page last put in; anything else is the person's
  const latest = useRef({ code, filePath, model, view });
  useEffect(() => { latest.current = { code, filePath, model, view }; });
  const asked = useRef('');                                 // the model last chosen: an answer for an earlier one is dropped
  useEffect(() => () => { asked.current = ''; }, []);

  const openPicker = async () => {
    setPicking((p) => !p);
    if (modelNames) return;
    try {
      setModelNames((await getModelNames()).model_names);
      setModelError('');
    } catch (e) {
      setPicking(false);
      setModelError(`The model list did not load: ${refusedFrom(e).message}`);
    }
  };

  /** Puts the model's JSON in both panes. Text of the person's own is offered back by an Undo. */
  const showModel = (found: ModelJson, as: ModelView) => {
    const before = { ...latest.current, provided: provided.current };
    const text = JSON.stringify(found[as], null, 2);
    provided.current = text;
    parseCode(text);
    setFilePath(as === 'example' ? `${found.model}.json` : `${found.model}.schema.json`);
    setModel(found);
    setView(as);
    if (!before.code.trim() || before.code === before.provided) return;
    const undo = registerToastAction(() => {
      provided.current = before.provided;
      parseCode(before.code);
      setFilePath(before.filePath);
      setModel(before.model);
      setView(before.view);
    });
    dispatch(showToast({ message: `${found.model} replaced what was in the editor`, type: 'warning', duration: 8000,
                         action: { id: undo, label: 'Undo' } }));
  };

  const chooseModel = async (name: string) => {
    asked.current = name;
    setModelError('');
    try {
      const found = await getModelJson(name);
      if (asked.current === name) showModel(found, latest.current.view);
    } catch (e) {
      if (asked.current === name) setModelError(`${name} did not load: ${refusedFrom(e).message}`);
    }
  };

  // Load from URL param or localStorage (Matrix Builder sends data via ?json=... or localStorage)
  const windowPath = useWindowPath();
  const updateWindowPath = useWindowManagerSafe()?.updateWindowPath;
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const jsonParam = params.get('json');
    const fromParam = params.get('from');
    if (jsonParam) {
      try { parseCode(decodeURIComponent(jsonParam)); } catch { /* ignore */ }
      window.history.replaceState({}, '', window.location.pathname);
    } else if (fromParam === 'matrix-builder') {
      const stored = localStorage.getItem('matrix-builder-bundle');
      if (stored) { parseCode(stored); localStorage.removeItem('matrix-builder-bundle'); setFilePath('matrix-builder-bundle.json'); }
      window.history.replaceState({}, '', window.location.pathname);
    }
    // The app's tab drops the query too, so JSON in the side menu comes back to this tab.
    if (windowPath?.includes('?')) updateWindowPath?.(windowPath, windowPath.split('?')[0], 'JSON');
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Actions
  const doFormat = () => { try { setCode(JSON.stringify(JSON.parse(code), null, 2)); setError(''); } catch (e: any) { setError(e.message); } };
  const doMinify = () => { try { setCode(JSON.stringify(JSON.parse(code))); setError(''); } catch (e: any) { setError(e.message); } };
  const doValidate = () => { try { JSON.parse(code); setError(''); alert('Valid JSON'); } catch (e: any) { setError(e.message); } };
  const doCopy = () => { navigator.clipboard.writeText(code); setCopied(true); setTimeout(() => setCopied(false), 1500); };
  const doClear = () => { setCode(''); setData({}); setError(''); setFilePath(''); setModel(null); };
  const doSample = () => { provided.current = SAMPLE_TEXT; setCode(SAMPLE_TEXT); setData(SAMPLE); setError(''); setFilePath('sample.json'); setModel(null); };

  // Save as .json file
  const doSave = () => {
    if (!code.trim()) return;
    const blob = new Blob([code], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filePath || 'data.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  // Drag splitter
  const dragging = useRef(false);
  const onMouseDown = () => { dragging.current = true; };
  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!dragging.current || !containerRef.current) return;
      const rect = containerRef.current.getBoundingClientRect();
      const pct = ((e.clientX - rect.left) / rect.width) * 100;
      setSplitPct(Math.max(20, Math.min(80, pct)));
    };
    const onUp = () => { dragging.current = false; };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => { window.removeEventListener('mousemove', onMove); window.removeEventListener('mouseup', onUp); };
  }, []);

  // File drop + file input
  const loadFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => { parseCode(reader.result as string); setFilePath(file.name); setModel(null); };
    reader.readAsText(file);
  };
  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file) loadFile(file);
  };
  const onFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) loadFile(file);
    e.target.value = '';
  };

  const stats = error ? null : jsonStats(data);
  const themeAttr = dark ? 'dark' : 'light';

  return (
    <div className="jt-root" data-jt-theme={themeAttr}>
      {/* Header */}
      <header className="jt-header">
        <h1><span>JSON</span> Tree</h1>
        {filePath ? (
          <span className="jt-header-file">{filePath}</span>
        ) : (
          <span className="jt-header-sub">{staff
            ? 'Paste, explore, edit, format — what you type stays in your browser'
            : 'Paste, explore, edit, format — free, no login, what you type stays in your browser'}</span>
        )}
        <span className="jt-header-right">
          {stats && (
            <span className="jt-stats">
              {stats.keys} keys · depth {stats.depth} · {stats.arrays} arrays · {stats.size}
            </span>
          )}
          <button className="jt-btn" onClick={() => setDark(!dark)} title="Toggle dark mode">
            {dark ? '☀' : '🌙'}
          </button>
        </span>
      </header>

      {/* Toolbar */}
      <div className="jt-toolbar">
        <button className="jt-btn jt-btn--primary" onClick={doFormat}>Format</button>
        <button className="jt-btn" onClick={doMinify}>Minify</button>
        <button className="jt-btn" onClick={doValidate}>Validate</button>
        <button className={`jt-btn ${copied ? 'jt-btn--copied' : ''}`} onClick={doCopy}>
          {copied ? 'Copied!' : 'Copy'}
        </button>
        <button className="jt-btn" onClick={doClear}>Clear</button>
        <button className="jt-btn" onClick={doSample}>Sample</button>
        <span className="jt-toolbar-divider" />
        <button className="jt-btn" onClick={doSave} title="Save as .json file">Save</button>
        {staff && (
          <>
            <span className="jt-toolbar-divider" />
            <button className="jt-btn" onClick={openPicker} aria-expanded={picking} title="Show a model's JSON fields as WebClerk defines them">
              Model{model ? `: ${model.model}` : '...'}
            </button>
            {model && (['example', 'schema'] as const).map((v) => (
              <button key={v} className={`jt-btn ${view === v ? 'jt-btn--primary' : ''}`} aria-pressed={view === v}
                title={v === 'example' ? 'A blank record of defaults, to copy and edit' : 'The types and descriptions'}
                onClick={() => showModel(model, v)}>
                {v === 'example' ? 'Example' : 'Schema'}
              </button>
            ))}
            {model && model.undefined.length > 0 && (
              <span className="jt-toolbar-msg">No definition: {model.undefined.join(', ')}</span>
            )}
            {model && model.withheld > 0 && (
              <span className="jt-toolbar-msg">Left out, your role does not view them: {model.withheld}</span>
            )}
            {modelError && <span className="jt-toolbar-error" role="alert">{modelError}</span>}
          </>
        )}
        {error && <span className="jt-toolbar-error">{error}</span>}
      </div>
      {staff && picking && modelNames && (
        <div className="jt-model-picker">
          <ModelPicker names={modelNames} current={model?.model} onPick={chooseModel} onClose={() => setPicking(false)} />
        </div>
      )}

      {/* Drop zone */}
      <input ref={fileInputRef} type="file" accept=".json,.txt" style={{ display: 'none' }} onChange={onFileInput} />
      <div
        onClick={() => fileInputRef.current?.click()}
        onDragOver={e => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={onDrop}
        className={`jt-dropzone ${dragOver ? 'jt-dropzone--active' : ''}`}
      >
        {dragOver ? 'Drop JSON file here' : 'Drop a .json file here, or click to browse'}
      </div>

      {/* Split pane: code + tree */}
      <div ref={containerRef} className="jt-split" onDragOver={e => e.preventDefault()} onDrop={onDrop}>

        {/* Code editor — width is dynamic (split drag) */}
        <div className="jt-code-pane" style={{ width: `${splitPct}%` }}>
          <div className="jt-pane-label">Code Editor — paste or drop a .json file</div>
          <textarea
            ref={codeRef}
            value={code}
            onChange={e => parseCode(e.target.value)}
            spellCheck={false}
            className="jt-code-editor"
            placeholder='Paste JSON here, or drop a .json file...'
          />
        </div>

        {/* Splitter */}
        <div className="jt-splitter" onMouseDown={onMouseDown} />

        {/* Tree view */}
        <div className="jt-tree-pane">
          <div className="jt-pane-label">Tree View — click values to edit, hover for actions</div>
          <div className="jt-tree-body">
            {error ? (
              <div className="jt-tree-empty">Fix the JSON error to see the tree</div>
            ) : (
              <JsonTree
                data={data}
                onChange={handleTreeChange}
                defaultExpanded
                maxHeight="none"
                theme={{
                  text: 'var(--jt-text)', textMuted: 'var(--jt-text-muted)',
                  border: 'var(--jt-border)', surfaceAlt: 'var(--jt-surface-alt)',
                  inputBg: 'var(--jt-input-bg)',
                }}
                style={{ border: 'none', background: 'transparent', display: 'flex', flexDirection: 'column', height: '100%' }}
              />
            )}
          </div>
        </div>
      </div>

      {/* Footer */}
      <div className="jt-footer">
        <span>webclerk.com/json-tree — free, open source, bottom-up</span>
        <span>
          All processing happens in your browser. What you type or load here is not sent to any server.
          {staff && ' Choosing a model reads its definition from WebClerk; nothing in the editor goes with the request.'}
        </span>
      </div>
    </div>
  );
}
