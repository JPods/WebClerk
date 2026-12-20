/**
 * DemoEmail — where email from demo, training and dev data goes (Bill, 2026-12-20: "users should fill in an email
 * address they want all demo emails sent to during their testing, generally their own").
 *
 * DemoEmailButton sits beside the person's name and says which address is filled in. DemoEmailPanel
 * is where it is filled in; it opens by itself when an email was not sent, and says so. Their login
 * email is offered, never filled in for them. The server decides who receives what
 * (backend/common/outbound_mail.py); on live data neither shows.
 */
import { useEffect, useState } from "react";
import { useDispatch } from "react-redux";
import apiClient from "@/api/axios";
import { refusedFrom } from "@/api/wcapi";
import { useAppSelector } from "@/store/hooks";
import { closeDemoEmail, forgetDemoEmail, openDemoEmail, setDemoEmail } from "@/store/slices/demoEmailSlice";
import "./DemoEmail.css";

export function DemoEmailButton({ className = "" }: { className?: string }) {
  const { mode, address } = useAppSelector((s) => s.demoEmail);
  const dispatch = useDispatch();
  if (mode === "real") return null;
  const missing = mode === "stopped" || !address;
  return (
    <button type="button" data-wc="demo-email-button" className={`${className} demo-email-button${missing ? " is-missing" : ""}`}
      title="This is not live data. All email you cause goes to this address and to no one else."
      onClick={() => dispatch(openDemoEmail())}>
      {mode === "stopped" ? "Email is off" : `Demo email: ${address || "fill in"}`}
    </button>
  );
}

export function DemoEmailPanel() {
  const { mode, address, message, notSent, open } = useAppSelector((s) => s.demoEmail);
  const { user, isAuthenticated, isLoading } = useAppSelector((s) => s.auth);
  const dispatch = useDispatch();
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const person = isAuthenticated && !isLoading ? user?.id : undefined;

  useEffect(() => {
    dispatch(forgetDemoEmail());
    if (!person) return;
    apiClient.get("/wcapi/me/")
      .then((res) => dispatch(setDemoEmail(res.data.data.demo_email)))
      .catch((e) => console.error("[demo email] could not read where demo email goes:", e));
  }, [person, dispatch]);

  useEffect(() => { if (open) { setDraft(address); setError(""); } }, [open, address]);

  if (!open) return null;

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const res = await apiClient.patch("/wcapi/me/", { demo_email: draft.trim() });
      dispatch(setDemoEmail(res.data.data.demo_email));
      dispatch(closeDemoEmail());
    } catch (err) {
      setError(refusedFrom(err, "The address was not saved").message);
    } finally { setBusy(false); }
  };

  return (
    <section className="demo-email-panel" data-wc="demo-email-panel" role="alertdialog" aria-labelledby="demo-email-title">
      <h2 id="demo-email-title">{notSent ? "An email was not sent" : "Demo email"}</h2>
      {notSent && <p>Your work is saved. Only the email was left out.</p>}
      {mode === "stopped" ? <p>{notSent || message}</p> : (
        <form onSubmit={save}>
          <p>{notSent || "This is not live data. All email you cause goes to this address and to no one else."}</p>
          <label>
            <span>Send my demo email to</span>
            <input type="email" data-wc="demo-email-input" autoComplete="email" value={draft}
              onChange={(e) => setDraft(e.target.value)} />
          </label>
          {user?.email && draft !== user.email && (
            <button type="button" className="demo-email-suggest" data-wc="demo-email-suggest" onClick={() => setDraft(user.email)}>
              Use my login email, {user.email}
            </button>
          )}
          {error && <p className="demo-email-error" role="status">{error}</p>}
          <p className="demo-email-hint">The email says who would have received it. One that was not sent is not sent by itself later.</p>
          <button type="submit" data-wc="demo-email-save" disabled={busy || draft.trim() === address}>Save</button>
        </form>
      )}
      <button type="button" data-wc="demo-email-close" onClick={() => dispatch(closeDemoEmail())}>Close</button>
    </section>
  );
}
