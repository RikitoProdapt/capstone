// 監査。セキュリティ管理が「何が起きたか」をたどる画面。改ざんの検査、trace id からの追跡、監査記録。
import { useState, type FormEvent } from 'react';
import type { AuditEvent } from '../api/types';
import { useApi, useAsync } from '../lib/app';
import { formatCount, formatTime } from '../lib/format';
import { Async, PageHead } from '../components/bits';

const EVENTS: Record<string, string> = {
  access_denied: 'Access denied',
  unmask: 'Unmask',
  adjustment_proposed: 'Adjustment proposed',
  approval_granted: 'Approval granted',
  approval_rejected: 'Approval rejected',
  adjustment_executed: 'Adjustment executed',
  adjustment_reconciled: 'Adjustment reconciled',
  adjustment_reversed: 'Adjustment reversed',
  adjustment_execution_failed: 'Execution failed',
  reversal_requested: 'Reversal requested',
  leakage_blocked: 'Leakage blocked',
  injection_blocked: 'Injection blocked',
  incident_confirmed: 'Cause confirmed',
  login: 'Sign in',
  logout: 'Sign out',
  role_revoked: 'Role revoked',
};
/** 出来事の名前。"access_denied:denied" のような「出来事:結果」の形も受ける。 */
export const eventLabel = (k: string): string => {
  const ev = k.split(':')[0] ?? k;
  return EVENTS[ev] ?? ev.replace(/_/g, ' ');
};
const FILTER = ['access_denied', 'unmask', 'adjustment_proposed', 'approval_granted', 'approval_rejected', 'adjustment_executed', 'adjustment_reversed', 'leakage_blocked', 'injection_blocked', 'incident_confirmed', 'login', 'role_revoked'];
const OUTCOME: Record<string, string> = { allowed: 'Allowed', denied: 'Denied', error: 'Error' };

export function AuditView() {
  const api = useApi();
  const chain = useAsync((s) => api.auditVerify(s), []);
  return (
    <>
      <PageHead
        title="Audit"
        right={
          chain.data &&
          (chain.data.ok ? (
            <span className="tag ok">Chain intact · {formatCount(chain.data.rows)} rows</span>
          ) : (
            <span className="tag attn">Chain broken at #{chain.data.broken_at_seq}</span>
          ))
        }
      />
      <TraceLookup />
      <Log />
    </>
  );
}

/** trace id から、その処理で残った監査記録をたどる(GET /audit?trace_id=)。 */
function TraceLookup() {
  const api = useApi();
  const [input, setInput] = useState('');
  const [traceId, setTraceId] = useState('');
  function submit(e: FormEvent) {
    e.preventDefault();
    setTraceId(input.trim().toLowerCase());
  }
  return (
    <section className="block" aria-labelledby="h-trace">
      <h2 id="h-trace">Trace</h2>
      <form className="lookup-inline" onSubmit={submit} role="search">
        <label htmlFor="trace-id" className="sr-only">
          Trace ID
        </label>
        <input id="trace-id" className="mono" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Trace ID" required pattern="[0-9a-fA-F]{32}" title="32 hex characters" spellCheck={false} />
        <button type="submit" className="btn">
          Trace
        </button>
      </form>
      {traceId && <TraceBody key={traceId} load={(s) => api.audit({ trace_id: traceId, limit: 200 }, s)} />}
    </section>
  );
}

function TraceBody({ load }: { load: (s: AbortSignal) => Promise<AuditEvent[]> }) {
  const state = useAsync(load, []);
  return (
    <Async state={state} isEmpty={(t) => t.length === 0} empty="No records for this trace">
      {(rows) => <AuditTable rows={[...rows].sort((a, b) => a.seq - b.seq)} />}
    </Async>
  );
}

function AuditTable({ rows }: { rows: AuditEvent[] }) {
  return (
    <table className="rows audit">
      <thead>
        <tr>
          <th scope="col" className="r">#</th>
          <th scope="col">Time (UTC)</th>
          <th scope="col">Actor</th>
          <th scope="col">Event</th>
          <th scope="col">Result</th>
          <th scope="col">Object</th>
          <th scope="col">Detail</th>
          <th scope="col">Trace</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((a) => (
          <tr key={a.seq}>
            <td className="r num dim">{a.seq}</td>
            <td className="num">{formatTime(a.at)}</td>
            <td className="mono">{a.actor}</td>
            <td>{eventLabel(a.event)}</td>
            <td>{a.outcome === 'allowed' ? <span className="dim">{OUTCOME[a.outcome]}</span> : <strong className="bad">{OUTCOME[a.outcome] ?? a.outcome}</strong>}</td>
            <td className="mono dim small">
              {a.object_type}
              {a.object_id && ` ${a.object_id}`}
            </td>
            <td className="mono dim small">
              {Object.entries(a.detail)
                .map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
                .join('  ')}
            </td>
            <td className="mono dim small trace-cell">{a.trace_id ?? '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Log() {
  const api = useApi();
  const [event, setEvent] = useState('');
  const state = useAsync((s) => api.audit({ event: event || undefined, limit: 200 }, s), [event], 15_000);
  return (
    <section className="block" aria-labelledby="h-audit">
      <div className="block-head">
        <h2 id="h-audit">Log</h2>
        <label className="sr-only" htmlFor="audit-event">
          Event
        </label>
        <select id="audit-event" value={event} onChange={(e) => setEvent(e.target.value)}>
          <option value="">All events</option>
          {FILTER.map((ev) => (
            <option key={ev} value={ev}>
              {eventLabel(ev)}
            </option>
          ))}
        </select>
      </div>
      <Async state={state} isEmpty={(d) => d.length === 0} empty="None">
        {(rows) => <AuditTable rows={rows} />}
      </Async>
    </section>
  );
}
