/* LastChecked: 2026-12-26 | WhereUsed: /packing route (order Workflow, Pack) | WhoCreated: Bill+Claude */
/**
 * PackingPage — pack an order into boxes and ship them (Bill, 2026-12-26, Q611: "Lets build these").
 *
 * Scan or type an item: it goes in the open box, one at a time, or "12 ABC" for twelve. Close the
 * box with its weight; a weight that does not fit its goods is refused until the packer confirms it.
 * Full cartons of an item are made in one step. Ship invoices what is in the boxes.
 * The server decides every step (order~packing, ~pack, ~unpack, ~tracking, ~ship); packing.ts holds the open box.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { getRecord, refusedFrom, saveRecord } from '@/api/wcapi';
import { callCommand } from '@/components/common/WorkflowSelect';
import { withDevIdentifier } from '@/components/common/DevIdentifier';
import {
  goodsWeight, itemsOf, leftNow, lineFor, putIn, quantityInFront, takeOut,
  type Box, type OpenBox, type PackLine, type Packing,
} from './packing';
import './packing.css';

const NO_SIZE = { weight: '', length: '', width: '', height: '' };
const NO_SHIPMENT = { carrier: '', service: '', freight_cost: '' };

const PackingPage: React.FC = () => {
  const [query, setQuery] = useSearchParams();
  const orderId = Number(query.get('order')) || 0;
  const [order, setOrder] = useState<any>(null);
  const [data, setData] = useState<Packing | null>(null);
  const [box, setBox] = useState<OpenBox>({});
  const [size, setSize] = useState(NO_SIZE);
  const [shipment, setShipment] = useState(NO_SHIPMENT);
  const [chosen, setChosen] = useState<string[]>([]);
  const [said, setSaid] = useState<{ text: string; refused?: boolean }>({ text: '' });
  const [invoice, setInvoice] = useState<{ id: number; ida: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const scanBox = useRef<HTMLInputElement>(null);

  const say = (text: string, refused = false) => setSaid({ text, refused });
  const load = useCallback(async () => {
    setData(await callCommand('order', orderId, 'packing', {}) as Packing);
  }, [orderId]);

  useEffect(() => {
    setBox({}); setChosen([]); setInvoice(null); setData(null); setOrder(null); setSaid({ text: '' });
    if (!orderId) return;
    getRecord('order', orderId).then((res: any) => { const r = res?.record || res; setOrder(r); setShipment({ ...NO_SHIPMENT, carrier: r?.ship_via || '' }); })
      .then(load).catch((e) => say(refusedFrom(e).message, true));
  }, [orderId, load]);

  // An open box is only on this screen until it is closed (WC2 warned before leaving one too).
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

  /** A weight that does not fit its goods is asked about; the same step again when confirmed. */
  const packBox = async (body: Record<string, unknown>) => {
    try {
      return await callCommand('order', orderId, 'pack', body);
    } catch (e) {
      const refusal = refusedFrom(e);
      if (refusal.code !== 'weight_differs' || !window.confirm(`${refusal.message}\n\nConfirm this weight?`)) throw e;
      return callCommand('order', orderId, 'pack', { ...body, confirm_weight: true });
    }
  };

  const lines = useMemo(() => data?.lines || [], [data]);
  const boxes = useMemo(() => data?.packages || [], [data]);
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

  const closeBox = () => step(async () => {
    const result = await packBox({ items: itemsOf(box), ...typedSize() });
    setBox({}); setSize(NO_SIZE);
    return `Box ${result.boxes[0]} is packed.`;
  });
  const cartons = (line: PackLine) => step(async () => {
    const quantity = lines.filter((l) => l.item_id === line.item_id).reduce((sum, l) => sum + l.left, 0);
    const result = await packBox({ cartons: { item_id: line.item_id, quantity } });
    return `${result.boxes.length} cartons of ${line.carton} packed.${result.left_over ? ` ${result.left_over} left for a box.` : ''}`;
  });
  const pallet = () => step(async () => {
    const result = await packBox({ pallet: chosen });
    setChosen([]);
    return `Pallet ${result.boxes[0]} holds ${chosen.length} boxes.`;
  });
  const undo = (b: Box, lineId?: number) => step(async () => {
    const result = await callCommand('order', orderId, 'unpack', { box: b.id, ...(lineId ? { line_id: lineId } : {}) });
    setChosen((now) => now.filter((id) => id !== b.id));
    return `Undone: ${result.unpacked}.`;
  });
  /** One box's tracking number: on the order while packed, on its invoice once shipped. */
  const track = (model: 'order' | 'invoice', id: number, b: Box, tracking: string) => {
    if (tracking.trim() === b.tracking) return;
    step(async () => {
      await callCommand(model, id, 'tracking', { box: b.id, tracking });
      return `Tracking of box ${b.id} saved.`;
    });
  };
  const trackingOf = (model: 'order' | 'invoice', id: number, b: Box) => (
    <input key={b.tracking} className="wc-pack-tracking" defaultValue={b.tracking} placeholder="tracking" disabled={busy}
      aria-label={`tracking of ${b.type} ${b.id}`} onBlur={(e) => track(model, id, b, e.target.value)} />
  );
  // The boxes on this screen, by number: one a second packer closed since is not shipped unseen.
  const ship = () => {
    const going = chosen.length ? chosen : boxes.map((b) => b.id);
    const what = `box ${going.join(', ')}`;
    if (!window.confirm(`Ship ${what}? This makes the invoice.`)) return;
    step(async () => {
      const result = await callCommand('order', orderId, 'ship', {
        shipping_data: { ...shipment, freight_cost: Number(shipment.freight_cost) || 0 },
        boxes: going,
      });
      setChosen([]);
      setInvoice({ id: result.invoice_id, ida: result.invoice_ida });
      setShipment((s) => ({ ...s, freight_cost: '' }));
      return `Shipped box ${result.boxes.join(', ')}.`;
    });
  };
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
          {said.text} {invoice && <Link to={`/invoice/${invoice.id}`}>Invoice {invoice.ida || invoice.id}</Link>}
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
                <button type="button" className="is-main" disabled={busy} onClick={closeBox} data-wc="close-box">Close box</button>
              </>
            )}
          </div>
          <div className="wc-pack-panel">
            <h2>Packed, not shipped</h2>
            {data && !boxes.length && <p className="wc-pack-muted">Nothing yet.</p>}
            <table><tbody>
              {boxes.map((b) => (
                <tr key={b.id}>
                  <td><label><input type="checkbox" checked={chosen.includes(b.id)} disabled={!!b.parent_id}
                    onChange={() => setChosen(chosen.includes(b.id) ? chosen.filter((id) => id !== b.id) : [...chosen, b.id])} />{' '}
                    {b.type} {b.id}</label>{b.parent_id && <span className="wc-pack-muted"> on pallet {b.parent_id}</span>}</td>
                  <td>{b.items.map((i) => (
                    <div key={i.line_id}>{i.quantity} {i.description}{' '}
                      <button type="button" disabled={busy} title={`Take ${i.description} out of box ${b.id}`} onClick={() => undo(b, i.line_id)}>×</button></div>
                  ))}</td>
                  <td className="is-num">{b.weight ? `${b.weight} lb` : ''}{b.weight_confirmed && <div className="wc-pack-muted">goods {b.goods_weight} lb</div>}</td>
                  <td>{trackingOf('order', orderId, b)}</td>
                  <td><button type="button" disabled={busy} onClick={() => undo(b)}>Undo</button></td>
                </tr>
              ))}
            </tbody></table>
            {boxes.length > 0 && (
              <>
                <div className="wc-pack-row">
                  {(['carrier', 'service', 'freight_cost'] as const).map((key) => (
                    <label key={key}>{key} <input value={shipment[key]} data-wc-field={key} type={key === 'freight_cost' ? 'number' : 'text'}
                      onChange={(e) => setShipment({ ...shipment, [key]: e.target.value })} /></label>
                  ))}
                </div>
                <div className="wc-pack-row">
                  <button type="button" className="is-main" disabled={busy || open} onClick={ship} data-wc="ship"
                    title={open ? 'Close the open box first' : ''}>{chosen.length ? `Ship ${chosen.length} chosen` : 'Ship all'}</button>
                  <button type="button" disabled={busy || !chosen.length || boxes.some((b) => chosen.includes(b.id) && b.type === 'pallet')} onClick={pallet}>Put chosen on a pallet</button>
                </div>
              </>
            )}
          </div>
          {!!data?.shipments.length && (
            <div className="wc-pack-panel">
              <h2>Shipped</h2>
              <table><tbody>
                {data.shipments.flatMap((s) => s.packages.map((b) => (
                  <tr key={`${s.invoice_id}-${b.id}`}>
                    <td><Link to={`/invoice/${s.invoice_id}`}>{s.invoice_ida || s.invoice_id}</Link></td>
                    <td>{b.type} {b.id}{b.parent_id && <span className="wc-pack-muted"> on pallet {b.parent_id}</span>}</td>
                    <td>{b.items.map((i) => `${i.quantity} ${i.description}`).join(', ')}</td>
                    <td>{trackingOf('invoice', s.invoice_id, b)}</td>
                  </tr>
                )))}
              </tbody></table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default withDevIdentifier(PackingPage, 'PackingPage');
