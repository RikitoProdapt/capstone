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
      <PageHead title="Copilot" sub="案件を選ぶと、その案件の記録だけを根拠に答えます。答えは提案までで、残高や設定は変えません。" />
      <div className="bind">
        {seesIncidents && (
          <label>
            インシデント
            <select value={incident ?? ''} onChange={(e) => e.target.value && navigate(`#/copilot?incident=${encodeURIComponent(e.target.value)}`)}>
              <option value="">選ぶ</option>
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
            加入者トークン
            <input className="mono" value={token} onChange={(e) => setToken(e.target.value)} placeholder="98XX-CIRCLE07-SUB_…" spellCheck={false} autoComplete="off" />
          </label>
          <button type="submit" className="btn">
            この加入者で始める
          </button>
        </form>
      </div>
      {incident ? (
        <>
          <p className="dim">
            案件: インシデント <span className="mono">{incident}</span>
          </p>
          <CopilotPanel scopeType="incident" scopeId={incident} suggestions={['原因は何で、影響はどれだけ?', '直近 7 日の料金変更で、この異常に合うものは?']} />
        </>
      ) : sub ? (
        <>
          <p className="dim">
            案件: 加入者 <span className="mono">{sub}</span>
          </p>
          <CopilotPanel scopeType="subscriber" scopeId={sub} suggestions={['昨日の引き落としを、記録を根拠に説明して', '対応の案は?']} />
        </>
      ) : (
        <p className="state dim">インシデントか加入者を選んでください。</p>
      )}
    </div>
  );
}
