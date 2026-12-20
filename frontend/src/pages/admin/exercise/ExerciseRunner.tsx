/**
 * ExerciseRunner — one short exercise on one real record of the demo data (Bill, 2026-12-20).
 *
 * The server made the record (setting~start); this shows it in the form everybody uses. A step
 * says what it is about beside the key field. On "Understood" the program enters the value the
 * way the form does, saves, reads the records again and shows was, is and what is normal. The
 * record is kept (Q435): the last dialog names it and opens it in its own window, or just closes.
 *
 * It stops, and says why, when a field is missing or found twice or a save is refused.
 */
import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import apiClient from '@/api/axios';
import { getRecord, getRecords } from '@/api/wcapi';
import { DbColumns } from '@/apps/common/components/panels/DbColumns';
import { showElapsed } from '@/components/clock/clock';
import { openUniversalPrint } from '@/components/print/UniversalPrint';
import type { PrintLayout } from '@/components/print/printLayoutTypes';
import { refusalMessage, type RecordFormActions } from '@/hooks/useRecordForm';
import { selectCompanyInfo } from '@/store/slices/companySlice';
import { command as journalCommand, LEDGER_COLUMNS, type Preview } from '../JournalEntriesPanel';
import ExerciseDialog from './ExerciseDialog';
import { figureAt, findTarget, isMet, saysChange, typeInto, valueOf,
         type Exercise, type ExerciseAct, type ExerciseStep, type NamedRecord, type Reading, type Started } from './exerciseScript';

const DbForm = React.lazy(() => import('@/components/common/DbForm'));

export const startExercise = async (id: number): Promise<Started> =>
  (await apiClient.post(`/wcapi/setting/${id}/start/`, {})).data.data.result;

/** How long a form, a field or a figure may take to come before the exercise stops. */
const WAIT_MS = 10000;
const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));

/** Asked again until it answers; its last error when it never does. */
async function until<T>(ask: () => T | Promise<T>): Promise<T> {
  const end = Date.now() + WAIT_MS;
  for (;;) {
    try { return await ask(); } catch (err) { if (Date.now() > end) throw err; }
    await pause(150);
  }
}

const show = (field: string) => (n: number): string => (field.endsWith('_ms') ? showElapsed(n) : String(Math.round(n * 100) / 100));

const ExerciseRunner: React.FC<{ exercise: Exercise; started: Started; onClosed: (made: NamedRecord, open: boolean) => void }> = ({ exercise, started, onClosed }) => {
  const { made, named } = started;
  const companyInfo = useSelector(selectCompanyInfo);
  const formRef = useRef<HTMLDivElement>(null);
  const actions = useRef<RecordFormActions>({});
  const register = useCallback((a: RecordFormActions) => { actions.current = a; }, []);
  const [index, setIndex] = useState(0);
  const [phase, setPhase] = useState<'finding' | 'ask' | 'busy' | 'done'>('finding');
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const [readings, setReadings] = useState<Reading[]>([]);
  const [entry, setEntry] = useState<Preview | null>(null);
  const [report, setReport] = useState<any>(null);
  const [stopped, setStopped] = useState('');
  const step: ExerciseStep = exercise.steps[index];
  const acts = !!(step.point || step.button);
  const last = index === exercise.steps.length - 1;

  const stop = (err: unknown) => { setStopped(refusalMessage(err)); setTarget(null); setPhase('done'); };
  const form = () => { if (!formRef.current) throw new Error('The form did not open.'); return formRef.current; };
  const read = async (of: string): Promise<any> => {
    const res: any = await getRecord(named[of].model, named[of].id);
    return res?.record || res;
  };
  const measure = async (): Promise<number[]> => {
    const records = new Map<string, any>();
    for (const e of step.expect || []) if (!records.has(e.of)) records.set(e.of, await read(e.of));
    return (step.expect || []).map((e) => figureAt(records.get(e.of), e.field));
  };

  // Each step first finds what it is about; nothing is asked before it is on the screen.
  useEffect(() => {
    let left = false;
    (async () => {
      const found = await until(() => {
        if (!form().querySelector(`[data-wc="${made.model}-detail"]`)) throw new Error(`The ${made.model} did not open.`);
        if (!acts) return null;
        if (step.panel) {
          const panel = [...form().querySelectorAll('[data-wc-panel]')].find((el) => el.getAttribute('data-wc-panel') === step.panel);
          if (!panel) throw new Error(`The ${step.panel} panel is not on this form.`);
          if (panel.hasAttribute('data-wc-collapsed')) panel.querySelector<HTMLElement>('[data-wc-panel-toggle]')?.click();
        }
        return findTarget(form(), step);
      });
      if (step.print) {
        const res: any = await getRecords('report', { ida: step.print, is_active: true });
        const one = res?.results?.[0];
        if (!one?.config?.form) throw new Error(`There is no printed form ${step.print} in this installation.`);
        if (!left) setReport(one);
      }
      if (!left) { setTarget(found); setPhase('ask'); }
    })().catch((err) => { if (!left) stop(err); });
    return () => { left = true; };
  }, [index]); // eslint-disable-line react-hooks/exhaustive-deps

  const doAct = async (act: ExerciseAct, now: number) => {
    const el = await until(() => findTarget(form(), act));
    if (act.button) {
      await until(() => { if ((el as HTMLButtonElement).disabled) throw new Error(`${el.textContent} cannot be pressed.`); });
      el.click();
      return;
    }
    const value = valueOf(act.enter, now);
    // A panel's own field has its own button; every other field is the form's, saved by the form.
    if (el instanceof HTMLInputElement) { typeInto(el, value); return; }
    const before = actions.current.save;
    const why = actions.current.enter ? actions.current.enter(act.point!, value) : 'The form is not ready.';
    if (why) throw new Error(why);
    // The form hands over a save that holds the new value once it has drawn it.
    const save = await until(() => {
      if (!actions.current.save || actions.current.save === before) throw new Error(`${act.point} did not take the value.`);
      return actions.current.save;
    });
    let refused = '';
    if (!(await save({ message: `${made.ida} saved`, onRefused: (said) => { refused = said; } }))) throw new Error(refused || 'The save was refused.');
  };

  const understood = async () => {
    setPhase('busy');
    try {
      const now = Date.now();
      const was = await measure();
      for (const act of [step, ...(step.then || [])]) await doAct(act, now);
      if (!step.expect) { next(); return; }
      // A button's work is done by the server in its own time: read until it shows, then say what is there.
      let seen: Reading[] = [];
      await until(async () => {
        const is = await measure();
        seen = step.expect!.map((e, i) => ({ ...e, was: was[i], is: is[i] }));
        if (!seen.every(isMet)) throw new Error('not yet');
      }).catch(() => undefined);
      setReadings(seen);
      if (step.show === 'journal_preview') setEntry(await journalCommand({ model: made.model as 'invoice', id: made.id, ida: made.ida }, 'journal_preview'));
      // The form drew itself again: point at the field it has now. A pressed button may be gone.
      setTarget(step.point && formRef.current?.querySelector(`[data-field-path="${CSS.escape(step.point)}"]`) ? findTarget(form(), step) : null);
      setPhase('done');
    } catch (err) { stop(err); }
  };

  const next = () => { setReadings([]); setEntry(null); setTarget(null); setPhase('finding'); setIndex((i) => i + 1); };

  const preview = async () => {
    try {
      await openUniversalPrint(() => read(made.model), companyInfo, report.config.form as PrintLayout,
        { autoprint: false, reportConfig: report.config, report: { id: report.id, name: report.name } });
    } catch (err) { stop(err); }
  };

  const closeButton = <button type="button" className="fs-btn" onClick={() => onClosed(made, false)} data-wc="exercise-close">Close</button>;
  const openButton = <button type="button" className="fs-btn" onClick={() => onClosed(made, true)} data-wc="exercise-open">Open {made.model} {made.ida}</button>;

  const amiss = readings.some((r) => !isMet(r));
  const alert = stopped || amiss ? formRef.current?.querySelector('[role="alert"]')?.textContent : '';
  return (
    <div className="fs-root db-root fs-exercise" data-theme="dark" data-wc="exercise" data-phase={stopped ? 'stopped' : phase}>
      <div className="fs-sim-bar fs-exercise-bar">
        <strong>{exercise.label}</strong>
        <span className="fs-sim-desc">Demo data. {made.model} {made.ida} is kept.</span>
        <span className="fs-steps-spacer" />
        {closeButton}
      </div>
      <div className="fs-exercise-form" ref={formRef}>
        <Suspense fallback={<div className="fs-empty">Loading {made.model}...</div>}>
          <DbForm modelName={made.model} recordId={made.id} onRegisterActions={register} />
        </Suspense>
      </div>
      {phase !== 'finding' && (
        <ExerciseDialog title={stopped ? 'The exercise stopped' : step.title} count={`${index + 1} of ${exercise.steps.length}`} target={target}
          buttons={stopped ? <>{openButton}{closeButton}</> : phase === 'ask' && acts
            ? <button type="button" className="fs-btn" onClick={understood} data-wc="exercise-understood">Understood</button>
            : phase === 'busy' ? <span className="fs-sim-desc">Working…</span>
              : <>
                  {step.print && <button type="button" className="fs-btn" onClick={preview} data-wc="exercise-preview">Preview</button>}
                  {last ? <>{openButton}{closeButton}</> : <button type="button" className="fs-btn" onClick={next} data-wc="exercise-next">Next</button>}
                </>}>
          {stopped ? <p role="alert" className="fs-error">{stopped}{alert ? ` ${alert}` : ''}</p> : phase !== 'done' ? <p>{step.instruction}</p> : (
            <>
              <table className="fs-exercise-changes">
                <thead><tr><th>field</th><th>was</th><th>is</th><th>normal</th></tr></thead>
                <tbody>
                  {readings.map((r) => (
                    <tr key={`${r.of}.${r.field}`} data-wc="exercise-reading" data-met={isMet(r)}>
                      <td>{r.of}.{r.field}</td><td>{show(r.field)(r.was)}</td><td>{show(r.field)(r.is)}</td>
                      <td>{saysChange(r.change, show(r.field))}{isMet(r) ? '' : ': not this time'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {amiss && <p role="alert" className="fs-error">This is not what normally happens. Tell an administrator what you see here.{alert ? ` ${alert}` : ''}</p>}
              {entry && (
                <div data-wc="exercise-entry">
                  <p className="fs-sim-desc">{entry.posted ? 'Posted' : 'Not posted: the entry it would make'}</p>
                  <DbColumns storageKey="exercise-entry" columns={LEDGER_COLUMNS} data={entry.entries} rowKey={(e) => `${e.account}:${e.debit}:${e.credit}`} />
                </div>
              )}
              {step.explanation && <p><strong>What is normal.</strong> {step.explanation}</p>}
            </>
          )}
          {(stopped || (last && (phase === 'done' || !acts))) && (
            <p data-wc="exercise-made">{made.model} {made.ida} stays in the demo data. Open it to see where it leads.</p>
          )}
        </ExerciseDialog>
      )}
    </div>
  );
};

export default ExerciseRunner;
