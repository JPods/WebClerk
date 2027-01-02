/**
 * DoorsTab: the Doors tab of the Alice page (Bill, 2027-01-02): the two doors into WebClerk, and how a file
 * becomes a bundle. Say only what the code does. Every link opens in its own browser window.
 */
import { useEffect, useState } from 'react';
import { everyRecord } from '@/api/everyRecord';
import { BASICS, COMMAND_GROUPS, IMPORTABLE } from './wcapiCommands';

const READMES = 'https://www.webclerk.com/readmes/#';
const BOX = 'border border-gray-200 dark:border-gray-700 rounded-lg p-4 space-y-3';
const TITLE = 'text-base font-bold text-gray-800 dark:text-gray-200';
const DOOR = 'text-sm font-bold text-gray-700 dark:text-gray-300';
const NAME = 'font-mono text-gray-800 dark:text-gray-200';

const CONTACT_BUNDLE = `{"records": [
  {"model_name": "contact",
   "uuid": "3f2c9a1e-7b4d-4c1e-9a0f-2d6b8e1c5a73",
   "name_first": "Ann", "name_last": "Lee",
   "email": "ann@example.com"}
]}`;

const STEPS = [
  ['Clean', 'outside WebClerk, with Alice, a spreadsheet or any tool: one row per record, our field names, a uuid on every row.'],
  ['Save', 'the JSON as a bundle. A superuser does this, or it arrives through a Connection. Nothing is applied yet.'],
  ['Preview', 'tries every row and changes nothing. It shows what is new, what is an update, what is refused and what looks like a duplicate.'],
  ['Approve', 'Alice signs, then Athena. If the content changes, both sign again.'],
  ['Import', 'a superuser applies it: every row, or none.'],
];

function Out({ to, children }: { to: string; children: React.ReactNode }) {
  return <a href={to} target="_blank" rel="noopener noreferrer" className="text-blue-600 dark:text-blue-400 underline">{children} ↗</a>;
}

type Connection = { id: number; name: string; purpose?: string | null; status?: string | null };

/** This installation's own Connections: the drafts are staged, waiting for an account and keys. */
function Connections() {
  const [rows, setRows] = useState<Connection[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    everyRecord('connection', { ordering: 'name' })
      .then((found) => setRows(found as Connection[]))
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);
  if (error) return <p className="text-red-600">The Connections were not loaded: {error}</p>;
  if (!rows) return <p>Loading...</p>;
  const list = (title: string, some: Connection[]) => (
    <div>
      <div className="font-semibold text-gray-700 dark:text-gray-300">{title}</div>
      {some.length === 0 && <p>None.</p>}
      <ul className="list-disc list-inside">
        {some.map((c) => <li key={c.id}><Out to={`/db/connection?id=${c.id}`}>{c.name}</Out></li>)}
      </ul>
    </div>
  );
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
      {list('Staged (draft): set up, not in use', rows.filter((c) => c.status === 'draft'))}
      {list('Active', rows.filter((c) => c.status === 'active'))}
    </div>
  );
}

export default function DoorsTab() {
  return (
    <div className="space-y-6 text-xs text-gray-600 dark:text-gray-400">
      <section className={BOX}>
        <h3 className={TITLE}>1. Two doors</h3>
        <p>There are only two ways for data to enter WebClerk. Both check who is asking, and both keep a record of what was done.</p>

        <h4 className={DOOR}>Door 1: wcapi, one record at a time</h4>
        <p>Every screen uses it. Four requests work on every model your role may use:</p>
        <ul className="space-y-1">
          {BASICS.map((b) => <li key={b.name}><span className={NAME}>{b.name}</span>: {b.what}. <code>{b.address}</code></li>)}
        </ul>
        <p>A command does more than a save. Its name is written <code>model~command</code>, and its address is <code>POST /wcapi/&lt;model&gt;/&lt;id&gt;/&lt;command&gt;/</code>; the few that name no record are in the guide.</p>
        {COMMAND_GROUPS.map((g) => (
          <details key={g.title} className="border border-gray-200 dark:border-gray-700 rounded">
            <summary className="p-2 cursor-pointer text-gray-700 dark:text-gray-300">{g.title}</summary>
            <ul className="p-3 pt-1 grid grid-cols-1 md:grid-cols-2 gap-x-4 gap-y-1">
              {g.commands.map(([name, what]) => <li key={name}><span className={NAME}>{name}</span>: {what}</li>)}
            </ul>
          </details>
        ))}
        <p><Out to={`${READMES}architecture-03-wcapi-gateway`}>The wcapi guide</Out></p>
        <p><strong>Example: Contact Paste.</strong> Paste names from an email or a spreadsheet. Your browser sorts them into columns, you correct them, and each person is saved through wcapi with their phones and address.</p>
        <p className="flex flex-wrap gap-4">
          <Out to="/tools/contact_paste.html">Contact Paste</Out>
          <Out to="https://vimeo.com/1223438506">Video: adding contacts (3 minutes)</Out>
        </p>

        <h4 className={DOOR}>Door 2: Connection and Bundle, many records at once</h4>
        <p>A <strong>Connection</strong> names an outside party and what it may do here. A <strong>Bundle</strong> is one delivery of records. This installation's Connections:</p>
        <Connections />
        <p className="flex flex-wrap gap-4">
          <Out to="/db/connection">All Connections</Out>
          <Out to="/db/bundle">All Bundles</Out>
          <Out to="/connection-console">Connection Console</Out>
        </p>
      </section>

      <section className={BOX}>
        <h3 className={TITLE}>2. From a file to a bundle</h3>
        <p><strong>WebClerk does not read your files.</strong> A spreadsheet, CSV, vCard or bank statement must first be cleaned up into a valid JSON bundle. Only then is it saved and processed.</p>
        <ol className="list-decimal list-inside space-y-1">
          {STEPS.map(([name, what]) => <li key={name}><strong className="text-gray-800 dark:text-gray-200">{name}:</strong> {what}</li>)}
        </ol>
        <p>A bundle can bring in: {IMPORTABLE.join(', ')}.</p>

        <h4 className={DOOR}>Example: contacts</h4>
        <p>For a long list. For a few people, use Contact Paste (door 1).</p>
        <p>Put one person on each row, split the name, remove duplicates, and give each new person a uuid. To update someone already here, use the uuid they have here.</p>
        <pre className="bg-gray-50 dark:bg-gray-900 border border-gray-200 dark:border-gray-700 rounded p-3 overflow-x-auto">{CONTACT_BUNDLE}</pre>
        <p className="flex flex-wrap gap-4">
          <Out to={`${READMES}getting-started-importing-data`}>How to clean and import</Out>
          <Out to="/db/contact">Contacts already here</Out>
        </p>

        <h4 className={DOOR}>Example: a bank statement</h4>
        <p>The Statement Sorter separates business lines from personal ones in your own browser and exports the business lines. Personal lines stay out of the company's records.</p>
        <p>A bundle cannot bring in cash yet, so a person enters the business lines as Cash.</p>
        <p className="flex flex-wrap gap-4">
          <Out to="https://webclerk.com/sort/">Statement Sorter</Out>
          <Out to="/db/cash">Cash</Out>
        </p>
        <p><Out to={`${READMES}architecture-bundle-import`}>The bundle format in full</Out></p>
      </section>
    </div>
  );
}
