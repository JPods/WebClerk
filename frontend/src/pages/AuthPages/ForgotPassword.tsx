/**
 * ForgotPassword — a person asks for a link to choose a new password (Bill, 2026-12-01).
 *
 * POST /wcapi/reset/ {email}. The server answers the same for every address, so this page
 * says the same: it never tells whether an address has an account. The emailed link opens
 * /accept, the page an invitation uses.
 *
 * LastChecked: 2026-12-01 | WhereUsed: Router (/reset-password), SignInForm | WhoCreated: Claude
 */
import React, { useState } from 'react';
import { Link } from 'react-router';
import apiClient from '@/api/axios';
import { refusedFrom } from '../../api/wcapi';
import AuthLayout from './AuthPageLayout';

const ForgotPassword: React.FC = () => {
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await apiClient.post('/wcapi/reset/', { email: email.trim() });
      setSent(true);
    } catch (err) {
      setError(refusedFrom(err, 'The request was not sent').message);
    } finally { setBusy(false); }
  };

  return (
    <AuthLayout>
      <div className="wc-console-request wc-auth-form" style={{ maxWidth: 420, margin: "0 auto" }}>
        <h1 className="wc-portal-section-title">Forgot your password</h1>
        {sent ? (
          <p>If that address has an account, a link is on its way. It works once, for 3 days.</p>
        ) : (
          <form onSubmit={submit}>
            <label className="wc-console-field"><span>Email</span>
              <input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            </label>
            {error && <div className="wc-console-notice wc-console-notice-error" role="status">{error}</div>}
            <button type="submit" disabled={busy || !email.trim()}>{busy ? 'Sending…' : 'Email me a link'}</button>
          </form>
        )}
        <p><Link to="/login">Back to sign in</Link></p>
      </div>
    </AuthLayout>
  );
};

export default ForgotPassword;
