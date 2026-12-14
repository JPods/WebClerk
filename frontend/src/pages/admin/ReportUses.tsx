/**
 * ReportUses — a report's recent uses, read-only (Bill, 2026-11-29: "a stack for 20 or so uses
 * with .metadata.used[{id, ida, who, when, how many records,...}]").
 *
 * The server keeps metadata.used (services/report_use.py): newest first, config.log.count of
 * them (default 20). No one edits it; every use is also in the Log.
 *
 * LastChecked: 2026-11-29 | WhereUsed: DataBrowser (report detail) | WhoCreated: Claude
 */
import React from 'react';
import { formatDt } from '@/utils/fieldFormatters';

type Use = { id?: number; ida?: string; who?: { id?: number; name?: string }; when?: number;
             count?: number; model?: string; output?: string };

const ReportUses: React.FC<{ record: Record<string, any> }> = ({ record }) => {
  const used: Use[] = Array.isArray(record?.metadata?.used) ? record.metadata.used : [];
  const kept = record?.config?.log?.count ?? 20;
  return (
    <section className="wc-report-uses" aria-label="Recent uses">
      <h4 className="wc-portal-section-title">Recent uses <span className="wc-console-hint">(last {kept}; every use is in the Log)</span></h4>
      {used.length === 0 ? <p className="wc-portal-empty">Not used yet.</p> : (
        <table className="wc-portal-table">
          <thead><tr><th>when</th><th>who</th><th>record</th><th className="wc-num">count</th><th>output</th></tr></thead>
          <tbody>
            {used.map((u, i) => (
              <tr key={`${u.when}-${i}`}>
                <td>{u.when ? formatDt(u.when, 'datetime', 'dt_created') : ''}</td>
                <td>{u.who?.name || u.who?.id || ''}</td>
                <td>{u.ida || u.id || (u.model ? `${u.model} list` : '')}</td>
                <td className="wc-num">{u.count ?? ''}</td>
                <td>{u.output || ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
};

export default ReportUses;
