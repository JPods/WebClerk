/**
 * JsonSchemaReference — printable field and JSON reference for every model the reader may view.
 *
 * Route: /json-schema, opened by "Print Reference" in the databrowser. Staff only: the shapes come from the server
 * (GET /wcapi/_model_json/). Anyone else is told so, and nothing is asked for. It stands outside the app's windows,
 * which would cut the print to what shows on screen.
 */
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { getEveryModelJson, refusedFrom, type ModelJson } from '@/api/wcapi';
import { ModelJsonTree } from '@/components/widgets/JsonSchemaTree';
import { inStaffApp } from '@/routes/openPages';
import { useAppSelector } from '@/store/hooks';

export default function JsonSchemaReference() {
  const restoring = useAppSelector((s) => s.auth.isLoading);
  const staff = useAppSelector((s) => inStaffApp(s.auth));
  const [models, setModels] = useState<ModelJson[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!staff) return;
    getEveryModelJson().then(setModels, (e) => setError(refusedFrom(e).message));
  }, [staff]);

  const apps = [...new Set((models || []).map((m) => m.app))].sort();
  return (
    <div className="jst-page">
      <div className="jst-page-head">
        <h1>JSON Envelope Reference</h1>
        {staff && models && <button onClick={() => window.print()}>Print</button>}
      </div>
      {!staff && !restoring && (
        <p className="jst-page-rule">This reference is for company staff. <Link to="/login">Sign in</Link> with a staff login, then open it again.</p>
      )}
      {(restoring || (staff && !models && !error)) && <p className="jst-note">Loading...</p>}
      {staff && error && <p className="jst-error" role="alert">The reference did not load: {error}</p>}
      {staff && models && (
        <p className="jst-page-rule">
          <strong>Rule:</strong> JSON envelope is the single source of truth.
          Scalar fields (<code>total</code>, <code>balance</code>) are denormalized query indexes — never
          read them for display or computation. Use <code>totals.total</code> not <code>total</code>.
        </p>
      )}
      {staff && apps.map((app) => (
        <section key={app}>
          <div className="jst-page-app">{app}</div>
          {models!.filter((m) => m.app === app).map((m) => (
            <div key={m.model} className="jst-page-model"><ModelJsonTree found={m} printMode /></div>
          ))}
        </section>
      ))}
    </div>
  );
}
