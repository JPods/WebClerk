/* LastChecked: 2026-12-19 | WhereUsed: ActionTimeHeader, TaskCard, ClockPage | WhoCreated: Bill+Claude */
/** ClockButton — start or stop the signed-in person's clock on one action. The only clock button. */
import { useEffect, useState } from "react";
import { clock, serverNow, showElapsed, useClocks } from "./clock";
import "./clock.css";

/** The elapsed time since a moment, counting. */
export const Elapsed: React.FC<{ since: number }> = ({ since }) => {
  const [now, setNow] = useState(serverNow);
  useEffect(() => {
    const t = setInterval(() => setNow(serverNow()), 1000);
    return () => clearInterval(t);
  }, []);
  return <>{showElapsed(now - since)}</>;
};

/** ``billable`` is the bill-to the action's screen shows, saved or not: a new piece takes it (Q516). */
const ClockButton: React.FC<{ actionId: number; big?: boolean; billable?: unknown }> = ({ actionId, big, billable }) => {
  const { running } = useClocks();
  const [busy, setBusy] = useState(false);
  const mine = running.find((r) => r.action_id === actionId);
  const press = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setBusy(true);
    await clock(mine ? "clock_out" : "clock_in", actionId, !mine && billable ? { billable } : {});
    setBusy(false);
  };
  return (
    <button type="button" data-wc="clock-button" disabled={busy || !actionId} onClick={press}
      className={`wc-clock-btn${mine ? " is-on" : ""}${big ? " is-big" : ""}`}
      title={mine ? "Stop your clock on this action" : "Start your clock on this action"}>
      {mine ? <>Stop · <Elapsed since={mine.dt_begin} /></> : "Clock In"}
    </button>
  );
};

export default ClockButton;
