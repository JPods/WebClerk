/**
 * SignUpForm: a stranger asks for an account (Bill, 2026-12-25, Q564 and Q625).
 *
 * POST /wcapi/signup/ {email, name_first, name_last, company}. No password is typed here and
 * nobody is signed in: the server emails a link that opens /accept, where the password is
 * chosen. The server answers the same for every address, so this page says what it said. An
 * installation that cannot send email refuses, and its reason is shown.
 *
 * LastChecked: 2026-12-25 | WhereUsed: pages/AuthPages/SignUp (/register) | WhoCreated: Claude
 */
import React, { useState } from "react";
import { Link } from "react-router";
import apiClient from "@/api/axios";
import { refusedFrom } from "../../api/wcapi";
import { PageRoutes } from "../../routes/Routes";

const FIELDS = [
  { name: "email", type: "email", autoComplete: "email" },
  { name: "name_first", type: "text", autoComplete: "given-name" },
  { name: "name_last", type: "text", autoComplete: "family-name" },
  { name: "company", type: "text", autoComplete: "organization" },
] as const;

type FieldName = (typeof FIELDS)[number]["name"];

export default function SignUpForm() {
  const [values, setValues] = useState<Record<FieldName, string>>({ email: "", name_first: "", name_last: "", company: "" });
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const res = await apiClient.post("/wcapi/signup/", Object.fromEntries(FIELDS.map((f) => [f.name, values[f.name].trim()])));
      setAnswer(res.data.message);
    } catch (err) {
      setError(refusedFrom(err, "The request was not sent").message);
    } finally { setBusy(false); }
  };

  return (
    <div className="wc-console-request wc-auth-form">
      <h1 className="wc-portal-section-title">Sign up</h1>
      {answer ? (
        <p>{answer} A link works once, for 3 days.</p>
      ) : (
        <form onSubmit={submit}>
          <p>We email you a link. You choose your password there.</p>
          {FIELDS.map((f) => (
            <label className="wc-console-field" key={f.name}><span>{f.name}</span>
              <input type={f.type} autoComplete={f.autoComplete} value={values[f.name]}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
            </label>
          ))}
          {error && <div className="wc-console-notice wc-console-notice-error" role="status">{error}</div>}
          <button type="submit" disabled={busy || !values.email.trim()}>{busy ? "Sending…" : "Email me a link"}</button>
        </form>
      )}
      <p><Link to={PageRoutes.login}>Already have an account? Sign in</Link></p>
    </div>
  );
}
