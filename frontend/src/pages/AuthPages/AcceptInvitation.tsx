/**
 * AcceptInvitation — a contact chooses a password: an invited one their first, a person who
 * forgot theirs a new one (Bill, 2026-12-01).
 *
 * The emailed link is /accept?c=<contact>&t=<token>. The server checks the token
 * (POST /wcapi/accept/), sets the password, and the person then signs in the ordinary way.
 *
 * LastChecked: 2026-12-01 | WhereUsed: Router (/accept) | WhoCreated: Claude
 */
import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import apiClient from '@/api/axios';
import { refusedFrom } from '../../api/wcapi';
import AuthLayout from './AuthPageLayout';

const AcceptInvitation: React.FC = () => {
  const [params] = useSearchParams();
  const [password, setPassword] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const differ = again.length > 0 && password !== again;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const res = await apiClient.post('/wcapi/accept/', { c: params.get('c'), t: params.get('t'), password });
      setEmail(res.data?.data?.email || '');
    } catch (err) {
      setError(refusedFrom(err, 'The password was not set').message);
    } finally { setBusy(false); }
  };

  return (
    <AuthLayout>
      <div className="wc-console-request wc-auth-form" style={{ maxWidth: 420, margin: "0 auto" }}>
        <h1 className="wc-portal-section-title">Choose a password</h1>
        {email !== null ? (
          <>
            <p>Done. You can sign in now{email ? ` as ${email}` : ''}.</p>
            <Link to="/login">Sign in</Link>
          </>
        ) : (
          <form onSubmit={submit}>
            <label className="wc-console-field"><span>Password</span>
              <input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </label>
            <label className="wc-console-field"><span>Password again</span>
              <input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
            </label>
            {differ && <div className="wc-console-notice wc-console-notice-error" role="status">The two do not match.</div>}
            {error && <div className="wc-console-notice wc-console-notice-error" role="status">{error}</div>}
            <button type="submit" disabled={busy || !password || password !== again}>{busy ? 'Saving…' : 'Set password'}</button>
          </form>
        )}
      </div>
    </AuthLayout>
  );
};

export default AcceptInvitation;
