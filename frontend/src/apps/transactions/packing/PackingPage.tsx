/* LastChecked: 2026-12-26 | WhereUsed: /packing route (order Workflow, Pack) | WhoCreated: Bill+Claude */
/**
 * PackingPage — pack an order into packages (Bill, 2026-12-26, Q611: "Lets build these").
 *
 * To Invoice with a weigh-and-count check in front. Scan or type an item: it goes in the open box, one at
 * a time, or "12 ABC" for twelve. "Keep, start another" saves it as an open package with its weight; the
 * weight, less the empty carton's (tare), is held to the goods' own, and one that does not fit is refused
 * until the packer confirms it. Full cartons of an item are made in one
 * step. "To invoice" closes the open packages onto one invoice (order~pack, which runs order~to_invoice);
 * from there it is an invoice like any other, and is corrected on its own page. What the shipper knows
 * (tracking, carrier, dates, freight) is recorded on each package when there is any (package~tracking). The server decides every step; packing.ts holds the open box.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { getRecord, refusedFrom, saveRecord } from '@/api/wcapi';
import { callCommand } from '@/components/common/WorkflowSelect';
import { withDevIdentifier } from '@/components/common/DevIdentifier';
import { dtToLocal, localDay } from '@/components/widgets/DtWidget';
import {
  goodsWeight, itemsOf, leftNow, lineFor, putIn, quantityInFront, takeOut, unweighed,
  type OpenBox, type Package, type PackLine, type Packing, type SentPackage,
} from './packing';
import './packing.css';

const NO_SIZE = { weight: '', tare: '', length: '', width: '', height: '' };

const NOTHING: Packing = { order_id: 0, lines: [], packages: [], invoices: [], found: null };
/** A UTC epoch ms as a date input takes it: the day it is where the shipper is. */
const dayOf = (ms: number) => localDay(dtToLocal(ms));
/** A day typed, as UTC epoch ms: that day at 23:59 where the shipper is (the date-only rule); 0 when cleared. */
const msOf = (day: string) => dtToLocal(day)?.getTime() ?? 0;

const PackingPage: React.FC = () => {
  const [query, setQuery] = useSearchParams();
  const orderId = Number(query.get('order')) || 0;
  const [order, setOrder] = useState<any>(null);
  const [data, setData] = useState<Packing | null>(null);
  const [box, setBox] = useState<OpenBox>({});
  const [size, setSize] = useState(NO_SIZE);
  const [said, setSaid] = useState<{ text: string; refused?: boolean }>({ text: '' });
  const [busy, setBusy] = useState(false);
  const scanBox = useRef<HTMLInputElement>(null);

  const say = (text: string, refused = false) => setSaid({ text, refused });
  const load = useCallback(async () => {
    setData(await callCommand('order', orderId, 'packing', {}) as Packing);
  }, [orderId]);

  useEffect(() => {
    setBox({}); setData(null); setOrder(null); setSaid({ text: '' });
    if (!orderId) return;
    getRecord('order', orderId).then((res: any) => setOrder(res?.record || res))
      .then(load).catch((e) => say(refusedFrom(e).message, true));
  }, [orderId, load]);

  // The box being filled is only on this screen until it is kept (WC2 warned before leaving one too).
  const open = Object.keys(box).length > 0;
  useEffect(() => {
    if (!open) return undefined;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [open]);

  /** One step at the server; the screen is read again after it. True when it was taken. */
  const step = useCallback(async (does: () => Promise<string>): Promise<boolean> => {
    setBusy(true);
    try {
      const done = await does();
      await load();
      say(done);
      return true;
    } catch (e) {
      say(refusedFrom(e).message, true);
      return false;
    } finally {
      setBusy(false);
      scanBox.current?.focus();
    }
  }, [load]);

  /** Asked with the package as sent, and once more with its weight confirmed if it does not fit its goods. */
  const askWeight = async <T,>(ask: (confirm: Record<string, unknown>) => Promise<T>): Promise<T> => {
    try {
      return await ask({});
    } catch (e) {
      const refusal = refusedFrom(e);
      if (refusal.code !== 'weight_differs' || !window.confirm(`${refusal.message}\n\nConfirm this weight?`)) throw e;
      return ask({ confirm_weight: true });
    }
  };
  /** This package, weighed and counted by the server, then kept open. */
  const keepOpen = (sent: SentPackage) => askWeight((confirm) =>
    callCommand('order', orderId, 'pack', { close: false, packages: [{ ...sent, ...confirm }] }));

  const { lines, packages, invoices } = data || NOTHING;
  const waiting = packages.filter((p) => p.status === 'open');
  const goods = goodsWeight(box, lines);
  const typedSize = () => Object.fromEntries(Object.entries(size).filter(([, v]) => v !== '').map(([k, v]) => [k, Number(v)]));

  const add = (line: PackLine, quantity: number) => {
    const result = putIn(box, line, quantity);
    if (result.refused) { say(result.refused, true); return; }
    setBox(result.box);
    say(`${quantity} ${line.item_ida} in the box. ${leftNow(line, result.box)} left.`);
  };

  const scan = async (text: string) => {
    if (!text.trim()) return;
    const look = async (code: string) => (await callCommand('order', orderId, 'packing', { code }) as Packing).found!;
    const split = quantityInFront(text);
    setBusy(true);
    try {
      let quantity = 1;
      let found: number;
      try {
        found = await look(text.trim());
      } catch (e) {
        if (!split || refusedFrom(e).code !== 'unknown_code') throw e;
        ({ quantity } = split);
        found = await look(split.code);
      }
      const line = lineFor(lines, found, box);
      if (line) add(line, quantity);
    } catch (e) {
      say(refusedFrom(e).message, true);
    } finally {
      setBusy(false);
      if (scanBox.current) { scanBox.current.value = ''; scanBox.current.focus(); }
    }
  };

  const thisBox = (): SentPackage => ({ items: itemsOf(box), ...typedSize() });
  const emptyBox = () => { setBox({}); setSize(NO_SIZE); };
  const keepBox = () => step(async () => {
    await keepOpen(thisBox());
    emptyBox();
    return 'The package is kept, on no invoice yet.';
  });
  const cartons = (line: PackLine) => step(async () => {
    const quantity = Math.floor(lines.filter((l) => l.item_id === line.item_id).reduce((sum, l) => sum + l.left, 0) / line.carton) * line.carton;
    const made = await keepOpen({ cartons: { item_id: line.item_id, quantity } });
    return `${made.packages.length} cartons of ${line.carton} are kept, on no invoice yet.`;
  });
  /** One invoice of every open package, and of the box being filled if there is one. */
  const toInvoice = () => step(async () => {
    const kept: SentPackage[] = waiting.map((p) => ({ package_id: p.id }));
    const result = await askWeight((confirm) => callCommand('order', orderId, 'pack', {
      packages: open ? [...kept, { ...thisBox(), ...confirm }] : kept }));
    emptyBox();
    return [`${result.packages.length} packed on invoice ${result.invoice_ida}.`, ...result.messages].join(' ');
  });
  /** What the shipper knows of a package, any of it, none of it required. */
  const record = (p: Package, what: string, body: Record<string, unknown>, command = 'tracking') => step(async () => {
    await callCommand('package', p.id, command, body);
    return `${what} of ${p.ida} saved.`;
  });
  const insuredValue = (p: Package) => field(p, 'insured_value', String(p.insurance?.insured_value || ''), (value) =>
    record(p, 'insured_value', { insured: Number(value) > 0, insured_value: Number(value) }, 'insure'), 'number');
  const field = (p: Package, name: string, value: string, save: (now: string) => void, type = 'text') => (
    <label key={name}>{name}{' '}
      <input key={value} type={type} className="wc-pack-tracking" defaultValue={value} disabled={busy} aria-label={`${name} of ${p.ida}`}
        onBlur={(e) => { if (e.target.value.trim() !== value) save(e.target.value.trim()); }} /></label>
  );
  const packageRow = (p: Package, more: React.ReactNode) => (
    <div key={p.id} className="wc-pack-package">
      <div className="wc-pack-row">
        <Link to={`/package/${p.id}`}>{p.ida}</Link>
        <span className="wc-pack-muted">{p.kind}, {p.status}</span>
        <span>{p.contents.items.map((i) => `${i.quantity} ${i.ida}`).join(', ')}</span>
        {!!p.measure.weight && <span>{p.measure.weight} lb</span>}
        {!!p.measure.tare && <span className="wc-pack-muted">tare {p.measure.tare} lb</span>}
        {p.measure.weight_confirmed && <span className="wc-pack-muted">goods {p.measure.goods_weight} lb, confirmed by {p.measure.confirmed_by}{' '}
          {p.measure.dt_confirmed ? new Date(p.measure.dt_confirmed).toLocaleString() : ''}</span>}
        {!p.measure.weighed && <span className="wc-pack-muted">not weighed</span>}
        {p.measure.weighed && !p.measure.goods_weight && <span className="wc-pack-muted">weight not checked: an item has no unit weight</span>}
      </div>
      <div className="wc-pack-row">{more}</div>
    </div>
  );
  /** The item's carton quantity or unit weight, set from here (WC2 let the bench set them). */
  const setOnItem = (line: PackLine, shipping: Record<string, unknown>, changed: boolean) => {
    if (!line.item_id || !changed) return;
    step(async () => {
      const saved = await saveRecord('item', { id: line.item_id, prefs: { shipping } });
      // A save may be taken and still leave a field out, and says so (a role that may not set it).
      const left = (Array.isArray(saved?.messages) ? saved.messages : []).find((m: unknown) => String(m).startsWith('Not saved'));
      if (left) throw new Error(left);
      return `Saved on item ${line.item_ida}.`;
    });
  };

  if (!orderId) {
    return (
      <div className="wc-pack">
        <h1>Packing</h1>
        <form className="wc-pack-row" onSubmit={(e) => {
          e.preventDefault();
          const id = Number(new FormData(e.currentTarget).get('order'));
          if (id) setQuery({ order: String(id) });
        }}>
          <label>order id: <input name="order" type="number" min={1} autoFocus /></label>
          <button type="submit" className="is-main">Open</button>
          <span className="wc-pack-muted">Or open an order and choose Workflow, Pack.</span>
        </form>
      </div>
    );
  }

  return (
    <div className="wc-pack" data-wc="packing">
      <div className="wc-pack-row">
        <strong>Pack order <Link to={`/order/${orderId}`}>{order?.ida || orderId}</Link></strong>
        <span>{typeof order?.company === 'string' ? order.company : order?.company?.name || ''}</span>
      </div>
      <form className="wc-pack-row" onSubmit={(e) => { e.preventDefault(); scan(scanBox.current?.value || ''); }}>
        <input ref={scanBox} className="wc-pack-scan" placeholder="scan or type an item, or 12 ABC" aria-label="scan"
          autoFocus autoComplete="off" readOnly={busy} data-wc-field="scan" />
        <span role="status" className={`wc-pack-said${said.refused ? ' is-refused' : ''}`}>
          {said.text}
        </span>
      </form>
      <div className="wc-pack-cols">
        <div className="wc-pack-panel">
          <h2>Order lines</h2>
          {!data && !said.refused && <p className="wc-pack-muted">Reading the order…</p>}
          <table>
            <thead><tr><th>item</th><th className="is-num">ordered</th><th className="is-num">packed</th><th className="is-num">left</th>
              <th className="is-num">lb each</th><th className="is-num">carton</th><th /></tr></thead>
            <tbody>
              {lines.map((line) => {
                const left = leftNow(line, box);
                return (
                  <tr key={line.line_id} className={box[line.line_id] ? 'is-in-box' : left ? '' : 'is-done'}>
                    <td><strong>{line.item_ida}</strong> <span className="wc-pack-muted">{line.item_name}</span></td>
                    <td className="is-num">{line.ordered}</td>
                    <td className="is-num">{line.packed}</td>
                    <td className="is-num">{left}</td>
                    <td className="is-num"><input key={`w${line.weight_each}`} className="wc-pack-num" type="number" min={0} step="any" disabled={busy || !line.item_id}
                      defaultValue={line.weight_each ?? ''} aria-label={`weight of one ${line.item_ida}`}
                      onBlur={(e) => setOnItem(line, { weight: { value: Number(e.target.value) || 0, unit: 'lb' } },
                        Number(e.target.value || 0) !== (line.weight_each ?? 0))} /></td>
                    <td className="is-num"><input key={`c${line.carton}`} className="wc-pack-num" type="number" min={1} disabled={busy || !line.item_id}
                      defaultValue={line.carton} aria-label={`${line.item_ida} in a carton`}
                      onBlur={(e) => setOnItem(line, { pack: { qty: Math.max(1, Number(e.target.value) || 1) } },
                        Math.max(1, Number(e.target.value) || 1) !== line.carton)} /></td>
                    <td>
                      <button type="button" disabled={busy || !left} onClick={() => add(line, left)}>All</button>{' '}
                      <button type="button" disabled={busy || line.carton <= 1 || left < line.carton || open} onClick={() => cartons(line)}
                        title={line.carton > 1 ? `Make full cartons of ${line.carton}` : 'Enter how many go in a carton first'}>Cartons</button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div>
          <div className="wc-pack-panel">
            <h2>Open box</h2>
            {!open && <p className="wc-pack-muted">Empty. Scan an item to start.</p>}
            <table><tbody>
              {itemsOf(box).map(({ line_id, quantity }) => (
                <tr key={line_id}>
                  <td className="is-num">{quantity}</td><td>{lines.find((l) => l.line_id === line_id)?.item_ida}</td>
                  <td><button type="button" onClick={() => setBox(takeOut(box, line_id))}>Take out</button></td>
                </tr>
              ))}
            </tbody></table>
            {open && (
              <>
                <p className="wc-pack-muted">{goods == null
                  ? `The weight checks nothing here: ${unweighed(box, lines).join(', ')} has no unit weight. Enter it in "lb each", or count by hand.`
                  : `Goods weigh ${goods} lb. Enter weight with the carton, and tare, what the empty carton weighs. One unit too many or too few is then seen.`}</p>
                <div className="wc-pack-row">
                  {(['weight', 'tare', 'length', 'width', 'height'] as const).map((key) => (
                    <label key={key}>{key} {key === 'weight' || key === 'tare' ? 'lb' : 'in'}{' '}
                      <input className="wc-pack-num" type="number" min={0} step="any" value={size[key]} data-wc-field={key}
                        onChange={(e) => setSize({ ...size, [key]: e.target.value })} /></label>
                  ))}
                </div>
                <button type="button" disabled={busy} onClick={keepBox} data-wc="keep-box">Keep, start another</button>{' '}
              </>
            )}
            {(open || waiting.length > 0) && (
              <button type="button" className="is-main" disabled={busy} onClick={toInvoice} data-wc="to-invoice">To invoice</button>
            )}
          </div>
          {waiting.length > 0 && (
            <div className="wc-pack-panel">
              <h2>Open packages, on no invoice yet</h2>
              {waiting.map((p) => packageRow(p, <>
                {insuredValue(p)}
                <button type="button" disabled={busy} onClick={() => step(async () => {
                  await callCommand('package', p.id, 'void', {});
                  return `${p.ida} is void. Its goods are the order's to pack again.`;
                })}>Void</button>
              </>))}
            </div>
          )}
          {invoices.map((invoice) => (
            <div key={invoice.id} className="wc-pack-panel">
              <h2>Invoice <Link to={`/invoice/${invoice.id}`}>{invoice.ida || invoice.id}</Link></h2>
              {packages.filter((p) => p.invoice_id === invoice.id).map((p) => packageRow(p, <>
                {(['tracking', 'carrier', 'service'] as const).map((name) =>
                  field(p, name, p[name], (value) => record(p, name, { [name]: value })))}
                {(['dt_shipped', 'dt_delivered'] as const).map((name) =>
                  field(p, name, dayOf(p[name]), (day) => record(p, name, { [name]: msOf(day) }), 'date'))}
                {field(p, 'freight_cost', '', (value) => record(p, 'freight_cost', { freight_cost: Number(value) }), 'number')}
                {insuredValue(p)}
              </>))}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export default withDevIdentifier(PackingPage, 'PackingPage');
