// Copilot。会話は必ずインシデントか加入者の案件に結び付ける(記憶と権限の範囲を案件で区切るため)。
import { useState, type FormEvent } from 'react';
import { navigate, useApi, useAsync, useSession } from '../lib/app';
import { hasRole } from '../lib/logic';
import { PageHead } from '../components/bits';
import { CopilotPanel } from '../components/CopilotPanel';

export function CopilotView({ query }: { query: URLSearchParams }) {
  const api = useApi();
  const { me } = useSession();
  const incident = query.get('incident');
  const sub = query.get('sub');
  const seesIncidents = hasRole(me, 'ra_analyst', 'fraud_investigator');
  // 一覧が読めない役割では、インシデントの選択そのものを出さない。
  const incidents = useAsync((s) => (seesIncidents ? api.incidents(s) : Promise.resolve([])), [seesIncidents]);
  const [token, setToken] = useState(sub ?? '');

  function bindSub(e: FormEvent) {
    e.preventDefault();
    if (token.trim()) navigate(`#/copilot?sub=${encodeURIComponent(token.trim())}`);
  }

  return (
    <div className="copilot-page">
      <PageHead title="Copilot" />
      <div className="bind">
        {seesIncidents && (
          <label>
            Incident
            <select value={incident ?? ''} onChange={(e) => e.target.value && navigate(`#/copilot?incident=${encodeURIComponent(e.target.value)}`)}>
              <option value="">Choose</option>
              {(incidents.data ?? []).map((i) => (
                <option key={i.incident_id} value={i.incident_id}>
                  {i.incident_id} {i.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <form onSubmit={bindSub}>
          <label>
            Subscriber
            <input className="mono" value={token} onChange={(e) => setToken(e.target.value)} placeholder="98XX-CIRCLE07-SUB_…" spellCheck={false} autoComplete="off" />
          </label>
          <button type="submit" className="btn">
            Open
          </button>
        </form>
      </div>
      {incident ? (
        <>
          <CopilotPanel scopeType="incident" scopeId={incident} suggestions={['What is the root cause and the impact?', 'Which tariff changes in the last 7 days match?']} />
        </>
      ) : sub ? (
        <>
          <CopilotPanel scopeType="subscriber" scopeId={sub} suggestions={["Explain yesterday's deductions from the records", 'What should we do?']} />
        </>
      ) : (
        <p className="state dim">Choose an incident or a subscriber</p>
      )}
    </div>
  );
}
