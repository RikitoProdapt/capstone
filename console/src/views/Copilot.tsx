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
  const [target, setTarget] = useState<'incident' | 'subscriber'>(sub ? 'subscriber' : 'incident');

  function bindSub(e: FormEvent) {
    e.preventDefault();
    if (token.trim()) navigate(`#/copilot?sub=${encodeURIComponent(token.trim())}`);
  }

  return (
    <div className="copilot-page">
      <PageHead title="Copilot" />
      {/* 何について聞くかを、まず1つ選ぶ(インシデントか加入者か) */}
      <div className="bind">
        {seesIncidents && (
          <div className="segmented" role="tablist" aria-label="Ask about">
            {(['incident', 'subscriber'] as const).map((k) => (
              <button key={k} type="button" role="tab" aria-selected={target === k} className={target === k ? 'on' : ''} onClick={() => setTarget(k)}>
                {k === 'incident' ? 'Incident' : 'Subscriber'}
              </button>
            ))}
          </div>
        )}
        {seesIncidents && target === 'incident' ? (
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
        ) : (
          <form onSubmit={bindSub}>
            <label>
              Subscriber
              <input className="mono" value={token} onChange={(e) => setToken(e.target.value)} spellCheck={false} autoComplete="off" />
            </label>
            <button type="submit" className="btn">
              Ask about this subscriber
            </button>
          </form>
        )}
      </div>
      {incident && target === 'incident' && seesIncidents ? (
        <>
          <CopilotPanel scopeType="incident" scopeId={incident} suggestions={['What is the root cause and the impact?', 'Which tariff changes in the last 7 days match?']} />
        </>
      ) : sub && (target === 'subscriber' || !seesIncidents) ? (
        <>
          <CopilotPanel scopeType="subscriber" scopeId={sub} suggestions={["Explain yesterday's deductions from the records", 'What should we do?']} />
        </>
      ) : (
        <p className="state dim">Choose an incident or a subscriber</p>
      )}
    </div>
  );
}
