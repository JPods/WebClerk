/* LastChecked: 2026-12-19 | WhereUsed: /clock route | WhoCreated: Bill+Claude */
/**
 * ClockPage — running clocks and a way to start one, laid out for a phone (Bill, 2026-12-19:
 * "maybe as its own console so it is easy to see on a phone").
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getRecords, refusedFrom } from "@/api/wcapi";
import { useAppSelector } from "@/store/hooks";
import { PageRoutes } from "@/routes/Routes";
import { withDevIdentifier } from "@/components/common/DevIdentifier";
import ClockButton from "./ClockButton";
import { ClockList } from "./RunningClocks";
import { useClocks } from "./clock";
import "./clock.css";

const textOf = (a: any): string => (typeof a?.action === "string" ? a.action : a?.action?.en || Object.values(a?.action || {}).find(Boolean)) as string || `Action ${a?.id}`;
const isMine = (a: any, me: number) => Array.isArray(a?.assigned_to) && a.assigned_to.some((p: any) => Number(p?.id ?? p) === me);

const ClockPage: React.FC = () => {
  const me = useAppSelector((s) => s.auth.user) as any;
  const { running, read, message } = useClocks();
  const [actions, setActions] = useState<any[]>([]);
  const [find, setFind] = useState("");
  const [problem, setProblem] = useState("");

  useEffect(() => {
    getRecords("action", { status: "open", limit: 200 })
      .then((res: any) => setActions(Array.isArray(res?.results) ? res.results : []))
      .catch((err) => setProblem(refusedFrom(err, "Could not read the open actions.").message));
  }, []);

  const on = new Set(running.map((r) => r.action_id));
  const words = find.trim().toLowerCase();
  const offered = actions.filter((a) => !on.has(Number(a.id)))
    .filter((a) => (words ? `${a.ida} ${textOf(a)} ${a.project_name || ""}`.toLowerCase().includes(words) : isMine(a, Number(me?.id))))
    .slice(0, 20);

  return (
    <div className="wc-clock-page" data-wc="clock-page">
      <div className="wc-clock-page-in">
        <div className="wc-clock-row"><h1 className="wc-clock-grow">Clock</h1><Link to={PageRoutes.timesheet} className="wc-clock-plain">My Week</Link></div>
        {(message || problem) && <div role="alert" className="wc-clock-alert">{message || problem}</div>}
        <h2>Running</h2>
        {running.length ? <ClockList running={running} big /> : <div className="wc-clock-muted">{read ? "No clock is running." : "Reading…"}</div>}
        <h2>{words ? "Open actions found" : "Open actions assigned to you"}</h2>
        <input className="wc-clock-field" type="search" placeholder="Find an open action…" aria-label="Find an open action" value={find} onChange={(e) => setFind(e.target.value)} />
        <div className="wc-clocks-list">
          {offered.map((a) => (
            <div key={a.id} className="wc-clocks-item">
              <span className="wc-clocks-what"><Link to={`/action/${a.id}`}>{textOf(a)}</Link>
                {a.project_name && <span className="wc-clock-muted"><br />{a.project_name}</span>}</span>
              <ClockButton actionId={Number(a.id)} big />
            </div>
          ))}
          {!offered.length && <div className="wc-clock-muted">{words ? "No open action matches." : "None. Type to find another."}</div>}
        </div>
      </div>
    </div>
  );
};

export default withDevIdentifier(ClockPage, "ClockPage", "teal", "components/clock/ClockPage.tsx");
