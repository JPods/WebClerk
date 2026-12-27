/* LastChecked: 2026-12-26 | WhereUsed: /packing route (order Workflow, Pack) | WhoCreated: Bill+Claude */
/**
 * PackingPage — pack an order into boxes (Bill, 2026-12-26, Q611: "Lets build these").
 *
 * To Invoice with a weigh-and-count check in front. Scan or type an item: it goes in the open box, one at
 * a time, or "12 ABC" for twelve. Close the box with its weight; a weight that does not fit its goods is
 * refused until the packer confirms it. Full cartons of an item are made in one step. "To invoice" makes one
 * invoice of the closed boxes (order~pack, which runs order~to_invoice); from there it is an invoice
 * like any other, and is corrected on its own page. What the shipper knows (tracking, carrier, ship date)
 * is recorded here when there is any. The server decides every step; packing.ts holds the open box.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { getRecord, refusedFrom, saveRecord } from '@/api/wcapi';
import { callCommand } from '@/components/common/WorkflowSelect';
import { withDevIdentifier } from '@/components/common/DevIdentifier';
import {
  goodsWeight, itemsOf, leftAfter, leftNow, lineFor, putIn, quantityInFront, takeOut,
  type Box, type OpenBox, type PackLine, type Packing, type SentBox, type Shipment,
} from './packing';
import './packing.css';

const NO_SIZE = { weight: '', length: '', width: '', height: '' };

const NONE = { sent: [] as SentBox[], checked: [] as Box[] };

const PackingPage: React.FC = () => {
  const [query, setQuery] = useSearchParams();
  const orderId = Number(query.get('order')) || 0;
  const [order, setOrder] = useState<any>(null);
  const [data, setData] = useState<Packing | null>(null);
  const [box, setBox] = useState<OpenBox>({});
  /** Boxes closed and not invoiced yet: as sent, and as the server checked them. Only on this screen. */
  const [closed, setClosed] = useState<{ sent: SentBox[]; checked: Box[] }>(NONE);
  const [size, setSize] = useState(NO_SIZE);
  const [said, setSaid] = useState<{ text: string; refused?: boolean }>({ text: '' });
  const [busy, setBusy] = useState(false);
  const scanBox = useRef<HTMLInputElement>(null);

  const say = (text: string, refused = false) => setSaid({ text, refused });
  const load = useCallback(async () => {
    setData(await callCommand('order', orderId, 'packing', {}) as Packing);
  }, [orderId]);

  useEffect(() => {
    setBox({}); setClosed(NONE); setData(null); setOrder(null); setSaid({ text: '' });
    if (!orderId) return;
    getRecord('order', orderId).then((res: any) => setOrder(res?.record || res))
      .then(load).catch((e) => say(refusedFrom(e).message, true));
  }, [orderId, load]);

  // Boxes are only on this screen until they are invoiced (WC2 warned before leaving one too).
  const open = Object.keys(box).length > 0;
  useEffect(() => {
    if (!open && !closed.sent.length) return undefined;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [open, closed.sent.length]);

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

  /** Asked with the last box as sent, and once more with its weight confirmed if it does not fit its goods. */
  const askWeight = async <T,>(ask: (confirm: Record<string, unknown>) => Promise<T>): Promise<T> => {
    try {
      return await ask({});
    } catch (e) {
      const refusal = refusedFrom(e);
      if (refusal.code !== 'weight_differs' || !window.confirm(`${refusal.message}\n\nConfirm this weight?`)) throw e;
      return ask({ confirm_weight: true });
    }
  };
  /** The closed boxes and this one, checked by the server. Nothing is written. */
  const check = (added: SentBox) => askWeight(async (confirm) => {
    const sent = [...closed.sent, { ...added, ...confirm }];
    const { checked } = await callCommand('order', orderId, 'packing', { boxes: sent }) as Packing;
    return { sent, checked };
  });

  const lines = useMemo(() => leftAfter(data?.lines || [], closed.checked), [data, closed]);
  const shipments = useMemo(() => data?.shipments || [], [data]);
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

  const thisBox = (): SentBox => ({ items: itemsOf(box), ...typedSize() });
  const keep = (now: typeof closed) => { setClosed(now); setBox({}); setSize(NO_SIZE); };
  const closeBox = () => step(async () => {
    const now = await check(thisBox());
    keep(now);
    return `Box ${now.checked[now.checked.length - 1].id} is closed.`;
  });
  const cartons = (line: PackLine) => step(async () => {
    const quantity = Math.floor(lines.filter((l) => l.item_id === line.item_id).reduce((sum, l) => sum + l.left, 0) / line.carton) * line.carton;
    const now = await check({ cartons: { item_id: line.item_id, quantity } });
    const made = now.checked.length - closed.checked.length;
    setClosed(now);
    return `${made} cartons of ${line.carton} are closed.`;
  });
  /** One invoice of every closed box, and of the open one if there is one. */
  const toInvoice = () => step(async () => {
    const now = open ? await check(thisBox()) : closed;
    keep(now);
    const result = await callCommand('order', orderId, 'pack', { boxes: now.sent });
    setClosed(NONE);
    return [`Box ${result.boxes.join(', ')} is on invoice ${result.invoice_ida}.`, ...result.messages].join(' ');
  });
  /** What the shipper knows of an invoice's boxes, any of it, none of it required. */
  const record = (s: Shipment, what: string, body: Record<string, unknown>) => step(async () => {
    await callCommand('invoice', s.invoice_id, 'tracking', body);
    return `${what} saved.`;
  });
  const field = (label: string, value: string, save: (now: string) => void, type = 'text') => (
    <input key={value} type={type} className="wc-pack-tracking" defaultValue={value} placeholder={label} disabled={busy} aria-label={label}
      onBlur={(e) => { if (e.target.value.trim() !== value) save(e.target.value.trim()); }} />
  );
  const boxRow = (b: Box, tracking?: React.ReactNode) => (
    <tr key={b.id}>
      <td>{b.type} {b.id}</td>
      <td>{b.items.map((i) => <div key={i.line_id}>{i.quantity} {i.description}</div>)}</td>
      <td className="is-num">{b.weight ? `${b.weight} lb` : ''}{b.weight_confirmed && <div className="wc-pack-muted">goods {b.goods_weight} lb</div>}</td>
      <td>{tracking}</td>
    </tr>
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
            <thead><tr><th>item</th><th className="is-num">ordered</th><th className="is-num">in boxes</th><th className="is-num">left</th>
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
                <p className="wc-pack-muted">{goods == null ? 'Goods weight not known: an item here has no weight, so the box is not checked.' : `Goods weigh ${goods} lb.`}</p>
                <div className="wc-pack-row">
                  {(['weight', 'length', 'width', 'height'] as const).map((key) => (
                    <label key={key}>{key} {key === 'weight' ? 'lb' : 'in'}{' '}
                      <input className="wc-pack-num" type="number" min={0} step="any" value={size[key]} data-wc-field={key}
                        onChange={(e) => setSize({ ...size, [key]: e.target.value })} /></label>
                  ))}
                </div>
                <button type="button" disabled={busy} onClick={closeBox} data-wc="close-box">Close box, start another</button>{' '}
              </>
            )}
            {(open || closed.sent.length > 0) && (
              <button type="button" className="is-main" disabled={busy} onClick={toInvoice} data-wc="to-invoice">To invoice</button>
            )}
          </div>
          {closed.sent.length > 0 && (
            <div className="wc-pack-panel">
              <h2>Closed, not invoiced yet</h2>
              <table><tbody>{closed.checked.map((b) => boxRow(b))}</tbody></table>
              <button type="button" disabled={busy} onClick={() => setClosed(NONE)}>Empty these boxes</button>
            </div>
          )}
          {shipments.map((s) => (
            <div key={s.invoice_id} className="wc-pack-panel">
              <h2>Invoice <Link to={`/invoice/${s.invoice_id}`}>{s.invoice_ida || s.invoice_id}</Link></h2>
              <table><tbody>{s.packages.map((b) => boxRow(b,
                field(`tracking of ${b.type} ${b.id}`, b.tracking, (tracking) => record(s, `Tracking of ${b.type} ${b.id}`, { box: b.id, tracking }))))}</tbody></table>
              <div className="wc-pack-row">
                {field(`carrier of ${s.invoice_ida}`, s.carrier, (carrier) => record(s, 'Carrier', { carrier }))}
                {field(`service of ${s.invoice_ida}`, s.service, (service) => record(s, 'Service', { service }))}
                {field(`dt_shipped of ${s.invoice_ida}`, s.dt_shipped ? new Date(s.dt_shipped).toISOString().slice(0, 10) : '',
                  (day) => record(s, 'Ship date', { dt_shipped: day ? Date.parse(day) : 0 }), 'date')}
                {field(`freight_cost of ${s.invoice_ida}`, '', (freight) => record(s, 'Freight cost', { freight_cost: Number(freight) }), 'number')}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export default withDevIdentifier(PackingPage, 'PackingPage');
