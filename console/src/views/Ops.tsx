// 運用。取り込みの遅れ、エラー率、トークン数と費用、金額の指標。監査記録と、trace id からの検索。
import { useState, type FormEvent } from 'react';
import type { AuditEvent } from '../api/types';
import { useApi, useAsync, useSession } from '../lib/app';
import { formatAmount, formatCount, formatDuration, formatShare, formatTime, formatUsd } from '../lib/format';
import { hasRole } from '../lib/logic';
import { Async, Degraded, PageHead } from '../components/bits';

export function Ops() {
  const { me } = useSession();
  const admin = hasRole(me, 'security_admin');
  return (
    <>
      <PageHead title="運用" />
      <Metrics />
      {admin && <TraceLookup />}
      {admin && <Audit />}
    </>
  );
}

const COMPONENT: Record<string, string> = { intake: 'intake(マスク)', checks: 'checks(到着時の検査)', loader: 'loader(分析用の置き場)', detector: 'detector(まとめ・影響)' };
const ms = (v: number | null) => (v === null ? '—' : `${formatCount(Math.round(v))} ms`);

function Metrics() {
  const api = useApi();
  const state = useAsync((s) => api.opsMetrics(s), [], 10_000);
  return (
    <Async state={state}>
      {(m) => {
        const r = m.revenue;
        const lag = m.pipeline.reduce<number | null>((mx, c) => (c.lag_seconds === null ? mx : Math.max(mx ?? 0, c.lag_seconds)), null);
        const llm = m.llm.last_24h;
        return (
          <>
            <section className="block lead" aria-labelledby="h-rev">
              <h2 id="h-rev">金額の指標</h2>
              <dl className="figures">
                <div>
                  <dt>危険にさらされている収益(取り漏れ)</dt>
                  <dd className="num under">{formatAmount(r.revenue_at_risk.undercharged)}</dd>
                </div>
                <div>
                  <dt>返す義務のある額(取りすぎ)</dt>
                  <dd className="num over">{formatAmount(r.revenue_at_risk.overcharged)}</dd>
                </div>
                <div>
                  <dt>止めた取り漏れ</dt>
                  <dd className="num">{formatAmount(r.leakage_recovered.undercharge_stopped)}</dd>
                </div>
                <div>
                  <dt>返した補償(照合済み)</dt>
                  <dd className="num">{formatAmount(r.leakage_recovered.credits_refunded)}</dd>
                </div>
                <div>
                  <dt>開いているインシデント</dt>
                  <dd className="num">{formatCount(r.incidents_open)}</dd>
                </div>
                <div>
                  <dt>検知までの時間(中央値 / 95%)</dt>
                  <dd className="num">
                    {formatDuration(r.time_to_detect_seconds.median)} <span className="dim">/ {formatDuration(r.time_to_detect_seconds.p95)}</span>
                  </dd>
                </div>
              </dl>
              <p className="dim small">
                返した補償は {formatCount(r.leakage_recovered.credited_subscribers)} 加入者分。検知までの時間は、最初の出来事の時刻からインシデントを開くまで(
                {formatCount(r.time_to_detect_seconds.incidents)} 件)。
              </p>
            </section>
            <section className="block" aria-labelledby="h-pipe">
              <h2 id="h-pipe">取り込みと検知</h2>
              {m.pipeline.length === 0 ? (
                <p className="dim">まだ進み具合の記録がありません。</p>
              ) : (
                <>
                  <dl className="figures">
                    <div>
                      <dt>遅れ(最大)</dt>
                      <dd className="num">{formatDuration(lag)}</dd>
                    </div>
                  </dl>
                  <table className="rows">
                    <thead>
                      <tr>
                        <th scope="col">部品</th>
                        <th scope="col" className="r">遅れ(出来事から到着まで)</th>
                        <th scope="col" className="r">最後に進んでから</th>
                        <th scope="col" className="r">処理した件数</th>
                        <th scope="col" className="r">エラー</th>
                        <th scope="col" className="r">エラー率</th>
                        <th scope="col" className="r">最後の出来事(UTC)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {m.pipeline.map((c) => (
                        <tr key={c.component}>
                          <th scope="row">{COMPONENT[c.component] ?? c.component}</th>
                          <td className="r num">{formatDuration(c.lag_seconds)}</td>
                          <td className="r num">{formatDuration(c.idle_seconds)}</td>
                          <td className="r num">{formatCount(c.records)}</td>
                          <td className={`r num${c.errors > 0 ? ' bad' : ''}`}>{formatCount(c.errors)}</td>
                          <td className={`r num${(c.error_rate ?? 0) > 0 ? ' bad' : ''}`}>{formatShare(c.error_rate)}</td>
                          <td className="r num">{formatTime(c.last_event_time)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </section>
            <div className="cols two">
              <section className="block" aria-labelledby="h-api">
                <h2 id="h-api">API(直近 {m.api.window_minutes} 分)</h2>
                <dl className="figures">
                  <div>
                    <dt>リクエスト</dt>
                    <dd className="num">{formatCount(m.api.requests)}</dd>
                  </div>
                  <div>
                    <dt>エラー率(5xx)</dt>
                    <dd className={`num${(m.api.error_rate ?? 0) > 0 ? ' bad' : ''}`}>{formatShare(m.api.error_rate)}</dd>
                  </div>
                  <div>
                    <dt>拒否(401・403)</dt>
                    <dd className="num">{formatCount(m.api.denied)}</dd>
                  </div>
                  <div>
                    <dt>応答(中央値 / 95%)</dt>
                    <dd className="num">
                      {ms(m.api.p50_ms)} <span className="dim">/ {ms(m.api.p95_ms)}</span>
                    </dd>
                  </div>
                </dl>
              </section>
              <section className="block" aria-labelledby="h-llm">
                <h2 id="h-llm">言語モデル(直近 24 時間)</h2>
                {m.llm.degraded_turns_24h > 0 && (
                  <Degraded>
                    copilot の {formatCount(m.llm.copilot_turns_24h)} 回のうち {formatCount(m.llm.degraded_turns_24h)} 回は、言語モデルを使えず縮退モードで答えました。
                  </Degraded>
                )}
                <dl className="figures">
                  <div>
                    <dt>呼び出し</dt>
                    <dd className="num">{formatCount(llm.calls)}</dd>
                  </div>
                  <div>
                    <dt>エラー率</dt>
                    <dd className={`num${(llm.error_rate ?? 0) > 0 ? ' bad' : ''}`}>{formatShare(llm.error_rate)}</dd>
                  </div>
                  <div>
                    <dt>入力 / 出力トークン</dt>
                    <dd className="num">
                      {formatCount(llm.input_tokens)} <span className="dim">/ {formatCount(llm.output_tokens)}</span>
                    </dd>
                  </div>
                  <div>
                    <dt>費用</dt>
                    <dd className="num">{formatUsd(llm.cost_usd)}</dd>
                  </div>
                  <div>
                    <dt>所要(中央値 / 95%)</dt>
                    <dd className="num">
                      {ms(llm.p50_latency_ms)} <span className="dim">/ {ms(llm.p95_latency_ms)}</span>
                    </dd>
                  </div>
                </dl>
                <p className="dim small">
                  累計: {formatCount(m.llm.all_time.calls)} 回・{formatUsd(m.llm.all_time.cost_usd)}
                  {m.llm.by_model.map((b) => `・${b.model} ${formatCount(b.calls)} 回 ${formatUsd(b.cost_usd)}`).join('')}
                </p>
              </section>
            </div>
            <div className="cols two">
              <Counts id="h-sec" title="セキュリティの出来事(直近 24 時間)" data={m.security_24h} empty="出来事はありません。" />
              <Counts id="h-adj" title="是正の状態" data={m.adjustments_by_status} empty="是正はまだありません。" />
            </div>
          </>
        );
      }}
    </Async>
  );
}

function Counts({ id, title, data, empty }: { id: string; title: string; data: Record<string, number>; empty: string }) {
  const rows = Object.entries(data);
  return (
    <section className="block" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {rows.length === 0 ? (
        <p className="dim">{empty}</p>
      ) : (
        <table className="rows narrow">
          <tbody>
            {rows.map(([k, n]) => (
              <tr key={k}>
                <th scope="row" className="mono">
                  {k}
                </th>
                <td className="r num">{formatCount(n)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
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
      <h2 id="h-trace">トレース</h2>
      <p className="dim small">画面の答えやエラーに出る trace id を入れると、その処理で残った監査記録をたどれます。</p>
      <form className="lookup" onSubmit={submit} role="search">
        <label htmlFor="trace-id">trace id</label>
        <input id="trace-id" className="mono" value={input} onChange={(e) => setInput(e.target.value)} required pattern="[0-9a-fA-F]{32}" title="32 桁の 16 進数" spellCheck={false} />
        <button type="submit" className="btn">
          たどる
        </button>
      </form>
      {traceId && <TraceBody key={traceId} load={(s) => api.audit({ trace_id: traceId, limit: 200 }, s)} />}
    </section>
  );
}

function TraceBody({ load }: { load: (s: AbortSignal) => Promise<AuditEvent[]> }) {
  const state = useAsync(load, []);
  return (
    <Async state={state} isEmpty={(t) => t.length === 0} empty="この trace id の監査記録はありません。">
      {(rows) => <AuditTable rows={[...rows].sort((a, b) => a.seq - b.seq)} />}
    </Async>
  );
}

const EVENTS = ['access_denied', 'unmask', 'adjustment_proposed', 'approval_granted', 'approval_rejected', 'adjustment_executed', 'adjustment_reversed', 'leakage_blocked', 'injection_blocked', 'incident_confirmed', 'login', 'role_revoked'];
const OUTCOME: Record<string, string> = { allowed: '許可', denied: '拒否', error: 'エラー' };

function AuditTable({ rows }: { rows: AuditEvent[] }) {
  return (
    <table className="rows audit">
      <thead>
        <tr>
          <th scope="col" className="r">#</th>
          <th scope="col">時刻(UTC)</th>
          <th scope="col">誰が</th>
          <th scope="col">出来事</th>
          <th scope="col">結果</th>
          <th scope="col">対象</th>
          <th scope="col">詳細</th>
          <th scope="col">trace</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((a) => (
          <tr key={a.seq}>
            <td className="r num dim">{a.seq}</td>
            <td className="num">{formatTime(a.at)}</td>
            <td className="mono">{a.actor}</td>
            <td className="mono">{a.event}</td>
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

function Audit() {
  const api = useApi();
  const [event, setEvent] = useState('');
  const state = useAsync((s) => api.audit({ event: event || undefined, limit: 200 }, s), [event], 15_000);
  const chain = useAsync((s) => api.auditVerify(s), []);
  return (
    <section className="block" aria-labelledby="h-audit">
      <h2 id="h-audit">監査記録</h2>
      {chain.data && (
        <p className="small">
          {chain.data.ok ? (
            <span className="dim">つながりの検査: {formatCount(chain.data.rows)} 行、書き換えの跡なし。</span>
          ) : (
            <strong>つながりの検査: # {chain.data.broken_at_seq} で食い違いがあります。記録が書き換えられた疑いがあります。</strong>
          )}
        </p>
      )}
      <label className="inline">
        出来事
        <select value={event} onChange={(e) => setEvent(e.target.value)}>
          <option value="">すべて</option>
          {EVENTS.map((ev) => (
            <option key={ev} value={ev}>
              {ev}
            </option>
          ))}
        </select>
      </label>
      <Async state={state} isEmpty={(d) => d.length === 0} empty="該当する記録はありません。">
        {(rows) => <AuditTable rows={rows} />}
      </Async>
    </section>
  );
}
