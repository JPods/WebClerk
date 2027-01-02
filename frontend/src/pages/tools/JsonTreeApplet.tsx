/**
 * JSON Tree — free public JSON editor at webclerk.com/json-tree
 *
 * Paste JSON, explore as a tree, edit inline, format, validate, minify.
 * No login required. What is typed or loaded here never leaves the browser.
 * Side-by-side: code editor (left) + tree view (right).
 *
 * For staff (routes/openPages) it is a tab of the app, and a Model list turns it to a model's JSON definition beside
 * a record's values (JsonModelView), read only, under the same toolbar: Copy and Save (a file) take the record shown, and
 * the buttons that change the editor's text wait for the editor. The address holds the model and the record; the editor keeps its text
 * meanwhile, and nothing on the page is written to a record.
 */
import React, { useState, useCallback, useEffect, useRef } from 'react';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { getModelNames, refusedFrom } from '@/api/wcapi';
import { JsonTree } from '@/components/widgets/JsonTreeWidget';
import { ModelPicker } from '@/components/widgets/ModelPicker';
import { useWindowManagerSafe } from '@/context/WindowManagerContext';
import { useWindowInFront } from '@/context/WindowInFrontContext';
import { useWindowPath } from '@/context/WindowPathContext';
import { inStaffApp, isOpenPage } from '@/routes/openPages';
import { useAppSelector } from '@/store/hooks';
import { getUI } from '@/utils/contactUI';
import { JsonModelView, type ShownRecord } from './JsonModelView';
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

export default function JsonTreeApplet() {
  const staff = useAppSelector((s) => inStaffApp(s.auth));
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

  // ── A model and its record (staff): the window's address says which ──
  const windowPath = useWindowPath();
  const inFront = useWindowInFront();
  const windowManager = useWindowManagerSafe();
  const navigate = useNavigate();
  const chosen = new URLSearchParams(windowPath?.split('?')[1]);
  const model = staff ? chosen.get('model') : null;
  const id = chosen.get('id');
  const [picking, setPicking] = useState(false);
  const [modelNames, setModelNames] = useState<string[] | null>(null);
  const [listError, setListError] = useState('');
  /** The record shown, as Copy and Save take it; null while there is none. */
  const [shownRecord, setShownRecord] = useState<ShownRecord | null>(null);

  /** This tab's address becomes `next`. It is the app's only JSON tab (openPages.windowHolding). */
  const show = (next: string) => {
    if (!windowPath || !windowManager || next === windowPath) return;
    windowManager.updateWindowPath(windowPath, next, 'JSON');
    if (inFront) navigate(next, { replace: true });
  };
  // Back and Forward between two addresses of this page: the tab shows the one the browser went to.
  const location = useLocation();
  const moved = useNavigationType();
  useEffect(() => {
    const gone = location.pathname + location.search;
    if (moved === 'POP' && inFront && windowPath && gone !== windowPath && isOpenPage(location.pathname)) {
      windowManager?.updateWindowPath(windowPath, gone, 'JSON');
    }
  }, [location.key]); // eslint-disable-line react-hooks/exhaustive-deps -- once for each move, not for each change of the tab

  const recordAddress = (record: number) => `/json-tree?model=${encodeURIComponent(model!)}&id=${record}`;

  const openPicker = async () => {
    setPicking((p) => !p);
    if (modelNames) return;
    try {
      setModelNames((await getModelNames()).model_names);
      setListError('');
    } catch (e) {
      setPicking(false);
      setListError(`The model list did not load: ${refusedFrom(e).message}`);
    }
  };

  // Load from URL param or localStorage (Matrix Builder sends data via ?json=... or localStorage)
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
    // The app's tab drops what was handed over too, so JSON in the side menu comes back to this tab.
    if (jsonParam || fromParam) show('/json-tree');
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Actions
  const text = !model ? code : shownRecord ? JSON.stringify(shownRecord.values, null, 2) : '';
  const doFormat = () => { try { setCode(JSON.stringify(JSON.parse(code), null, 2)); setError(''); } catch (e: any) { setError(e.message); } };
  const doMinify = () => { try { setCode(JSON.stringify(JSON.parse(code))); setError(''); } catch (e: any) { setError(e.message); } };
  const doValidate = () => { try { JSON.parse(code); setError(''); alert('Valid JSON'); } catch (e: any) { setError(e.message); } };
  const doCopy = () => { navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1500); };
  const doClear = () => { setCode(''); setData({}); setError(''); setFilePath(''); };
  const doSample = () => { setCode(SAMPLE_TEXT); setData(SAMPLE); setError(''); setFilePath('sample.json'); };

  // Save as .json file
  const doSave = () => {
    if (!text.trim()) return;
    const blob = new Blob([text], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = (model ? shownRecord?.fileName : filePath) || 'data.json';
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
    reader.onload = () => { parseCode(reader.result as string); setFilePath(file.name); };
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
  const editorOnly = model ? { disabled: true, title: "This works on the editor's text. Choose No model to return to it." } : {};
  const modelButton = staff && (
    <>
      <button className="jt-btn" onClick={openPicker} aria-expanded={picking} title="Show a model's JSON definition beside a record's values">
        Model{model ? `: ${model}` : '...'}
      </button>
      {listError && <span className="jt-toolbar-error" role="alert">{listError}</span>}
    </>
  );
  const modelList = staff && picking && modelNames && (
    <div className="jt-model-picker">
      <ModelPicker names={modelNames} current={model ?? undefined} onClose={() => setPicking(false)}
        onPick={(name) => show(`/json-tree?model=${encodeURIComponent(name)}`)} />
    </div>
  );

  return (
    <div className="jt-root" data-jt-theme={themeAttr}>
      {/* Header */}
      <header className="jt-header">
        <h1><span>JSON</span> Tree</h1>
        {model ? (
          <span className="jt-header-sub">A model's definition beside a record's values — read only</span>
        ) : filePath ? (
          <span className="jt-header-file">{filePath}</span>
        ) : (
          <span className="jt-header-sub">{staff
            ? 'Paste, explore, edit, format — what you type stays in your browser'
            : 'Paste, explore, edit, format — free, no login, what you type stays in your browser'}</span>
        )}
        <span className="jt-header-right">
          {!model && stats && (
            <span className="jt-stats">
              {stats.keys} keys · depth {stats.depth} · {stats.arrays} arrays · {stats.size}
            </span>
          )}
          <button className="jt-btn" onClick={() => setDark(!dark)} title="Toggle dark mode">
            {dark ? '☀' : '🌙'}
          </button>
        </span>
      </header>

      {/* Toolbar: the same one with a model and without (Bill, 2027-01-01: "We need both") */}
      <div className="jt-toolbar" role="toolbar" aria-label="JSON">
        <button className="jt-btn jt-btn--primary" onClick={doFormat} {...editorOnly}>Format</button>
        <button className="jt-btn" onClick={doMinify} {...editorOnly}>Minify</button>
        <button className="jt-btn" onClick={doValidate} {...editorOnly}>Validate</button>
        <button className={`jt-btn ${copied ? 'jt-btn--copied' : ''}`} onClick={doCopy} disabled={!!model && !text}
          title={model ? "Copy the record's values" : undefined}>
          {copied ? 'Copied!' : 'Copy'}
        </button>
        <button className="jt-btn" onClick={doClear} {...editorOnly}>Clear</button>
        <button className="jt-btn" onClick={doSample} {...editorOnly}>Sample</button>
        <span className="jt-toolbar-divider" />
        <button className="jt-btn" onClick={doSave} disabled={!!model && !text}
          title={model ? "Save the record's values as a .json file on your computer" : 'Save as .json file'}>Save</button>
        {staff && <span className="jt-toolbar-divider" />}
        {modelButton}
        {!model && error && <span className="jt-toolbar-error">{error}</span>}
      </div>
      {modelList}

      {model && (
        <JsonModelView model={model} id={id} onShown={setShownRecord}
          onFound={(record) => show(recordAddress(record))} onPick={(record) => show(recordAddress(record))}
          onLeave={() => show('/json-tree')} />
      )}

      {!model && <>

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

      </>}

      {/* Footer */}
      <div className="jt-footer">
        <span>webclerk.com/json-tree — free, open source, bottom-up</span>
        <span>
          {model
            ? 'The definition and the record are read from WebClerk. Nothing on this page is saved to it.'
            : 'All processing happens in your browser. What you type or load here is not sent to any server.'}
        </span>
      </div>
    </div>
  );
}
