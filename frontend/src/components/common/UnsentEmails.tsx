/**
 * UnsentEmails — document emails that did not go by themselves, until the person sends or dismisses
 * each one (Bill, 2026-12-20: the mail server failed, or the cash is not money received from a customer). One
 * the company has turned off is not here (Q836).
 *
 * One panel holds them all, newest first, so saving twenty documents makes one list and not twenty
 * boxes. It covers no more than a corner and takes no focus. Close puts it away; the button beside the
 * person's name keeps the count. The list is the server's (backend/apps/transactions/services/
 * unsent_emails.py), so a reload or another computer shows the same one.
 */
import { useCallback, useEffect, useState } from "react";
import { useDispatch } from "react-redux";
import { Link } from "react-router-dom";
import apiClient from "@/api/axios";
import { recordPath, refusedFrom } from "@/api/wcapi";
import { useAppSelector } from "@/store/hooks";
import { forgetUnsentEmails, setUnsentEmails, showUnsentEmails, type UnsentEmail } from "@/store/slices/unsentEmailSlice";
import "./UnsentEmails.css";

const keyOf = (e: UnsentEmail) => `${e.model}-${e.id}`;

export function UnsentEmailsButton({ className = "" }: { className?: string }) {
  const { emails, older, open } = useAppSelector((s) => s.unsentEmail);
  const dispatch = useDispatch();
  const count = emails.length + older;
  if (!count) return null;
  return (
    <button type="button" data-wc="unsent-emails-button" className={`${className} unsent-emails-button`}
      title="Emails that were not sent. Open the list to send or dismiss them."
      onClick={() => dispatch(showUnsentEmails(!open))}>
      Unsent email: {count}
    </button>
  );
}

export function UnsentEmailsPanel() {
  const { emails, older, open, told } = useAppSelector((s) => s.unsentEmail);
  const { user, isAuthenticated, isLoading } = useAppSelector((s) => s.auth);
  const mode = useAppSelector((s) => s.demoEmail.mode);
  const dispatch = useDispatch();
  const [busy, setBusy] = useState("");
  const [said, setSaid] = useState("");
  const person = isAuthenticated && !isLoading ? user?.id : undefined;
  // a portal customer keeps none, and the server admits no such command from them
  const asks = person && user?.is_portal !== true;

  const run = useCallback(async (verb: string, body: object = {}) => {
    const res = await apiClient.post(`${recordPath("contact", person)}${verb}/`, body);
    const { result } = res.data.data;
    dispatch(setUnsentEmails(result));
    return result;
  }, [person, dispatch]);

  useEffect(() => { dispatch(forgetUnsentEmails()); setSaid(""); }, [person, dispatch]);
  useEffect(() => {
    if (!asks) return;
    run("unsent_emails").catch((e) => {
      console.error("[unsent emails] could not read the list:", e);
      setSaid("An email was not sent, and the list of unsent emails could not be read. Reload the page.");
    });
  }, [asks, told, run]);

  if (!open || !(emails.length || older || said)) return null;

  const act = async (verb: string, body: object, key: string, email?: UnsentEmail) => {
    setBusy(key); setSaid("");
    try {
      const result = await run(verb, body);
      if (email) setSaid(result.sent ? `Sent: ${email.subject}` : `Not sent. ${result.message}`);
    } catch (err) {
      setSaid(refusedFrom(err, "That did not work").message);
      await run("unsent_emails").catch((e) => console.error("[unsent emails] could not read the list:", e));
    } finally { setBusy(""); }
  };
  const count = emails.length + older;

  return (
    <section className="unsent-emails-panel" data-wc="unsent-emails-panel" role="status" aria-labelledby="unsent-emails-title">
      <h2 id="unsent-emails-title">{count === 0 ? "No unsent email" : count === 1 ? "1 email was not sent" : `${count} emails were not sent`}</h2>
      {count > 0 && <p>Your work is saved. Send the ones that should go.{mode !== "real" && " This is not live data, so one you send goes only to your demo address."}</p>}
      {said && <p className="unsent-emails-said" data-wc="unsent-emails-said">{said}</p>}
      <ul>
        {emails.map((e) => (
          <li key={keyOf(e)} data-wc="unsent-email">
            <Link to={`/${e.model}/${e.id}`}>{e.model} {e.ida}</Link>
            <span>{e.subject}</span>
            <span>To: {e.to.join(", ") || "nobody now"}</span>
            <span className="unsent-emails-why">{e.detail}</span>
            <span>
              <button type="button" className="is-send" data-wc="unsent-email-send" disabled={!!busy || !e.to.length}
                onClick={() => act("send_email", { model: e.model, record_id: e.id }, keyOf(e), e)}>{busy === keyOf(e) ? "Sending…" : "Send"}</button>
              <button type="button" data-wc="unsent-email-dismiss" disabled={!!busy}
                onClick={() => act("dismiss_email", { model: e.model, record_id: e.id }, "dismiss")}>Do not send</button>
            </span>
          </li>
        ))}
      </ul>
      {older > 0 && <p>And {older} older ones, which this list no longer holds.</p>}
      <button type="button" data-wc="unsent-emails-close" onClick={() => { setSaid(""); dispatch(showUnsentEmails(false)); }}>{count ? "Close, keep the list" : "Close"}</button>
      {count > 1 && <button type="button" data-wc="unsent-emails-clear" disabled={!!busy}
        onClick={() => act("dismiss_email", { all: true }, "dismiss")}>Send none of them</button>}
    </section>
  );
}
