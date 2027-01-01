/* LastChecked: 2026-12-19 | WhereUsed: Router FloatingWidgets, ClockPage | WhoCreated: Bill+Claude */
/**
 * RunningClocks — the signed-in person's running clocks, on every screen (Bill, 2026-12-19:
 * "a floating dialog of showing running time-captures"). It shows only while a clock runs; it is
 * dragged by its title and folded to one line, and remembers both. The dialog that asks about a
 * second clock, or one left on, is here too, since a clock can be started from any screen.
 */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useAppSelector } from "@/store/hooks";
import { getUI, setUI } from "@/utils/contactUI";
import { PageRoutes } from "@/routes/Routes";
import { parseDatetimeInput } from "@/utils/fieldFormatters";
import { Elapsed } from "./ClockButton";
import { cancelQuestion, clearMessage, clock, forgetClocks, readClocks, showElapsed, toLocalInput, useClocks, type ClockQuestion, type RunningClock } from "./clock";
import "./clock.css";

/** Each running clock: what it is on, how long, and Stop. */
export const ClockList: React.FC<{ running: RunningClock[]; big?: boolean }> = ({ running, big }) => (
  <div className="wc-clocks-list">
    {running.map((r) => (
      <div key={r.id} className="wc-clocks-item" data-wc="running-clock">
        <span className="wc-clocks-what">
          <Link to={`/action/${r.action_id}`}>{r.action}</Link>
          {(r.order || r.notes) && <span className="wc-clock-muted"><br />{[r.order && `${r.order} ${r.company}`.trim(), r.notes].filter(Boolean).join(" · ")}</span>}
        </span>
        <span className="wc-clocks-elapsed"><Elapsed since={r.dt_begin} /></span>
        <button type="button" className={`wc-clock-btn is-on${big ? " is-big" : ""}`} onClick={() => clock("clock_out", r.action_id, { span: r.id })}>Stop</button>
      </div>
    ))}
  </div>
);

const Ask: React.FC<{ question: ClockQuestion }> = ({ question }) => {
  const [stopped, setStopped] = useState(() => toLocalInput(Date.now()));
  // the stop field holds minutes, so the start is counted from its minute
  const end = stopped ? parseDatetimeInput(stopped) : null;
  const hours = question.kind === "too_long" && end ? (end - Math.floor(question.dtIn / 60000) * 60000) / 3600000 : null;
  const tooLong = hours !== null && hours > 24;         // the server takes a day at most (action_clock.LONGEST_MS)
  return (
    <div className="wc-clock-veil">
      <div className="wc-clock-dialog" role="dialog" aria-modal="true" aria-label="Clock" data-wc="clock-question">
        {question.kind === "running" ? <>
          <strong>You are already timing:</strong>
          {question.running.map((r) => <div key={r.id}>{r.action} · <Elapsed since={r.dt_begin} /></div>)}
          <div className="wc-clock-row">
            <button type="button" autoFocus className="wc-clock-btn" onClick={() => clock("clock_in", question.actionId, { running: "stop", ...(question.billable ? { billable: question.billable } : {}) })}>Stop it, start this one</button>
            <button type="button" className="wc-clock-plain" onClick={() => clock("clock_in", question.actionId, { running: "keep", ...(question.billable ? { billable: question.billable } : {}) })}>Keep both running</button>
            <button type="button" className="wc-clock-plain" onClick={cancelQuestion}>Cancel</button>
          </div>
        </> : <>
          <div>{question.message}</div>
          <div className="wc-clock-times">
            <span>The work started:</span>
            <strong data-wc="clock-started">{new Date(question.dtIn).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</strong>
            <span>Clock time until now:</span>
            <strong data-wc="clock-until-now"><Elapsed since={question.dtIn} /></strong>
            <label htmlFor="wc-clock-stopped">The work stopped:</label>
            <input id="wc-clock-stopped" className="wc-clock-field" type="datetime-local" value={stopped} onChange={(e) => setStopped(e.target.value)} />
            <span>Hours:</span>
            <strong data-wc="clock-hours">{hours === null ? "" : showElapsed(hours * 3600000)}</strong>
          </div>
          {tooLong && <div className="wc-clock-muted">More than a day. Change the stop to when the work really ended, then save.</div>}
          <div className="wc-clock-row">
            <button type="button" className="wc-clock-btn" disabled={hours === null || hours <= 0 || tooLong}
              onClick={() => clock("clock_out", question.actionId, { span: question.id, dt_out: parseDatetimeInput(stopped) })}>Save the stop</button>
            <button type="button" className="wc-clock-plain" onClick={cancelQuestion}>Cancel</button>
          </div>
        </>}
      </div>
    </div>
  );
};

interface Place { x: number; y: number; folded: boolean }

const RunningClocks: React.FC<{ showList?: boolean }> = ({ showList = true }) => {
  const me = useAppSelector((s) => s.auth.user) as any;
  const { running, question, message } = useClocks();
  const [place, setPlace] = useState<Place | null>(() => getUI<Place | null>("clock.window", null));
  const box = useRef<HTMLDivElement>(null);
  const held = useRef<{ dx: number; dy: number } | null>(null);
  const staff = !!me?.id && me.is_portal !== true;

  useEffect(() => {
    if (!staff) return;
    readClocks(Number(me.id));
    return forgetClocks;
  }, [staff, me?.id]);

  if (!staff) return null;
  const folded = !!place?.folded;
  const keep = (next: Place) => { setPlace(next); setUI("clock.window", next); };
  const here = (): Place => {
    const r = box.current?.getBoundingClientRect();
    return { x: r?.left ?? 16, y: r?.top ?? 16, folded };
  };
  const down = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("button,a")) return;
    const r = box.current!.getBoundingClientRect();
    held.current = { dx: e.clientX - r.left, dy: e.clientY - r.top };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const move = (e: React.PointerEvent) => {
    if (!held.current) return;
    setPlace({ x: e.clientX - held.current.dx, y: e.clientY - held.current.dy, folded });
  };
  const up = () => { if (held.current) { held.current = null; keep(here()); } };
  // kept on the screen, whatever screen it was last placed on
  const at = place && (place.x || place.y)
    ? { left: Math.max(0, Math.min(place.x, window.innerWidth - 140)), top: Math.max(0, Math.min(place.y, window.innerHeight - 40)), bottom: "auto" }
    : undefined;

  return (
    <>
      {showList && (running.length > 0 || message) && (
        <div ref={box} className="wc-clocks-float" style={at} data-wc="running-clocks">
          <div className="wc-clocks-head" onPointerDown={down} onPointerMove={move} onPointerUp={up}>
            <span className="wc-clock-grow">{running.length === 1 ? "1 clock running" : `${running.length} clocks running`}
              {folded && running[0] && <> · <Elapsed since={running[0].dt_begin} /></>}</span>
            <Link to={PageRoutes.clock} className="wc-clock-muted" title="Open the clock page">open</Link>
            <button type="button" className="wc-clock-plain" aria-expanded={!folded} onClick={() => keep({ ...here(), folded: !folded })}>{folded ? "show" : "fold"}</button>
          </div>
          {message && <div role="alert" className="wc-clocks-item wc-clock-alert"><span className="wc-clocks-what">{message}</span>
            <button type="button" className="wc-clock-plain" onClick={clearMessage}>×</button></div>}
          {!folded && <ClockList running={running} />}
        </div>
      )}
      {question && <Ask key={`${question.kind}${question.actionId}`} question={question} />}
    </>
  );
};

export default RunningClocks;
