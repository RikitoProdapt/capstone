// 運用。「流れは健全か」を最初に答える。部品ごとの状態 → 金額の指標 → 取り込みの詳細 → API と言語モデル → 出来事の数。
import type { Adjustment, OpsMetrics } from '../api/types';
import { useApi, useAsync, useSession } from '../lib/app';
import { hasRole, visibleViews } from '../lib/logic';
import { TraceLookup } from '../components/Trace';
import { formatAmount, formatCount, formatDuration, formatShare, formatTime, formatUsd, statusLabel, adjustmentState } from '../lib/format';
import { Async, Degraded, PageHead } from '../components/bits';
import { eventLabel } from './Audit';

const COMPONENT: Record<string, string> = { intake: 'Intake', checks: 'Checks', loader: 'Loader', detector: 'Detector' };
const ms = (v: number | null) => (v === null ? '—' : `${formatCount(Math.round(v))} ms`);
/** 最後に進んでからこれより長いと「止まっている」。 */
const STALL_SECONDS = 600;

// note: 今は動いているが、前に落ちた(面は塗らず、文字だけ注意の色)
type Health = { label: string; tone: 'ok' | 'note' | 'warn' | 'attn' };

/** 部品の状態。いま落ちている(failing)が最優先。累計のエラーは直った後も残るので、それだけでは落ちていると言わない。 */
function componentHealth(c: OpsMetrics['pipeline'][number]): Health {
  if (c.failing) return { label: 'Failing', tone: 'attn' };
  if ((c.idle_seconds ?? 0) > STALL_SECONDS) return { label: 'Stalled', tone: 'warn' };
  if (c.errors > 0) return { label: 'Recovered', tone: 'note' };
  return { label: 'Healthy', tone: 'ok' };
}

export function Ops() {
  const api = useApi();
  const { me } = useSession();
  const state = useAsync((s) => api.opsMetrics(s), [], 10_000);
  // 是正の件数は承認の画面と同じ分け方(要対応・取り消し待ちを状態とは別に)。見られない役割は、サーバーの状態ごとの件数
  // 是正を読めない役割(セキュリティ管理など)は問い合わせない(拒否が監査記録に積もり、否定の試みと見分けにくくなる)
  const readsAdjustments = visibleViews(me).includes('approvals');
  const adjs = useAsync(
    (s) => (readsAdjustments ? api.adjustments(s).catch(() => null) : Promise.resolve(null)),
    [readsAdjustments],
    10_000,
  );
  return (
    <>
      <PageHead title="Operations" />
      <Async state={state}>{(m) => <Body m={m} adjs={adjs.data ?? null} />}</Async>
      {/* セキュリティ管理は監査の画面でたどる。分析担当はここで区間だけを見る(ops.traces) */}
      {hasRole(me, 'ra_analyst') && <TraceLookup />}
    </>
  );
}

function Body({ m, adjs }: { m: OpsMetrics; adjs: Adjustment[] | null }) {
  const adjRows: [string, number, 'bad' | 'warn-text' | null][] = adjs
    ? Object.values(
        adjs.reduce<Record<string, [string, number, 'bad' | 'warn-text' | null]>>((acc, a) => {
          const st = adjustmentState(a);
          const tone = st.tag.includes('attn') ? 'bad' : st.tag.includes('warn') ? 'warn-text' : null;
          acc[st.label] = [st.label, (acc[st.label]?.[1] ?? 0) + 1, tone];
          return acc;
        }, {}),
      ).sort((x, y) => (x[2] === 'bad' ? 0 : x[2] ? 1 : 2) - (y[2] === 'bad' ? 0 : y[2] ? 1 : 2))
    : Object.entries(m.adjustments_by_status).map(([k, n]) => [statusLabel(k), n, k === 'failed' ? 'bad' : null]);
  const r = m.revenue;
  const llm = m.llm.last_24h;
  const apiHealth: Health = (m.api.error_rate ?? 0) > 0.01 ? { label: 'Errors', tone: 'attn' } : { label: 'Healthy', tone: 'ok' };
  const llmHealth: Health =
    (llm.error_rate ?? 0) > 0.05 ? { label: 'Errors', tone: 'attn' } : m.llm.degraded_turns_24h > 0 ? { label: 'Fallback', tone: 'warn' } : { label: 'Healthy', tone: 'ok' };

  return (
    <>
      <section className="block lead" aria-labelledby="h-rev">
        <h2 id="h-rev">Revenue</h2>
        <dl className="figures">
          <div>
            <dt>Leakage at risk</dt>
            <dd className="num under">{formatAmount(r.revenue_at_risk.undercharged)}</dd>
          </div>
          <div>
            {/* 返す義務の残り: 見つかった取りすぎから、補償で払った分を差し引いた額 */}
            <dt>Overcharge outstanding</dt>
            <dd className="num over">
              {formatAmount(r.revenue_at_risk.overcharged_outstanding)}
              {r.revenue_at_risk.overcharged_outstanding < r.revenue_at_risk.overcharged && (
                <span className="figure-note">of {formatAmount(r.revenue_at_risk.overcharged)} found</span>
              )}
            </dd>
          </div>
          <div>
            <dt>Open incidents</dt>
            <dd className="num">{formatCount(r.incidents_open)}</dd>
          </div>
          <div>
            <dt>Time to detect · p50 / p95</dt>
            <dd className="num">
              {formatDuration(r.time_to_detect_seconds.median)} <span className="dim">/ {formatDuration(r.time_to_detect_seconds.p95)}</span>
            </dd>
          </div>
        </dl>
        {/* 済んだ分は2段目に一段小さく(最初に目に入るのは、いま危ない額) */}
        <dl className="figures secondary">
          <div>
            <dt>Leakage stopped</dt>
            <dd className="num under">{formatAmount(r.leakage_recovered.undercharge_stopped)}</dd>
          </div>
          <div>
            {/* 実行の済んだ補償(突き合わせの前も)。突き合わせまで済んだ分は添え書き */}
            <dt>Credits paid · {formatCount(r.leakage_recovered.paid_items)}</dt>
            <dd className="num">
              {formatAmount(r.leakage_recovered.credits_paid)}
              <span className="figure-note">{formatAmount(r.leakage_recovered.credits_refunded)} reconciled</span>
            </dd>
          </div>
        </dl>
      </section>

      <section className="block" aria-labelledby="h-pipe">
        <h2 id="h-pipe">
          Pipeline
          <a className="small head-link" href="#/live">
            Watch live
          </a>
        </h2>
        {m.pipeline.length === 0 ? (
          <p className="dim">No progress yet</p>
        ) : (
          <table className="rows">
            <thead>
              <tr>
                <th scope="col">Component</th>
                <th scope="col">Status</th>
                <th scope="col" className="r">Lag</th>
                <th scope="col" className="r">Idle</th>
                <th scope="col" className="r">Records</th>
                <th scope="col" className="r">Errors</th>
                <th scope="col" className="r">Error rate</th>
                <th scope="col" className="r">Last event (UTC)</th>
              </tr>
            </thead>
            <tbody>
              {m.pipeline.map((c) => {
                const h = componentHealth(c);
                return (
                  <tr key={c.component}>
                    <th scope="row">{COMPONENT[c.component] ?? c.component}</th>
                    <td>
                      <span className={`tag${h.tone === 'note' ? '' : ` ${h.tone}`}`}>{h.label}</span>
                    </td>
                    <td className="r num">{formatDuration(c.lag_seconds)}</td>
                    <td className="r num">{formatDuration(c.idle_seconds)}</td>
                    <td className="r num">{formatCount(c.records)}</td>
                    <td className={`r num${shown(c.error_rate) ? ' bad' : ''}`}>{formatCount(c.errors)}</td>
                    <td className={`r num${shown(c.error_rate) ? ' bad' : ''}`}>{formatShare(c.error_rate)}</td>
                    <td className="r num">{formatTime(c.last_event_time)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>

      <div className="cols two">
        <section className="block" aria-labelledby="h-api">
          <h2 id="h-api">
            API · {m.api.window_minutes} min <span className={`tag ${apiHealth.tone}`}>{apiHealth.label}</span>
          </h2>
          <dl className="figures">
            <div>
              <dt>Requests</dt>
              <dd className="num">{formatCount(m.api.requests)}</dd>
            </div>
            <div>
              <dt>5xx rate</dt>
              <dd className={`num${shown(m.api.error_rate) ? ' bad' : ''}`}>{formatShare(m.api.error_rate)}</dd>
            </div>
            <div>
              <dt>403 responses</dt>
              <dd className="num">{formatCount(m.api.denied)}</dd>
            </div>
            <div>
              <dt>Latency · p50 / p95</dt>
              <dd className="num">
                {ms(m.api.p50_ms)} <span className="dim">/ {ms(m.api.p95_ms)}</span>
              </dd>
            </div>
          </dl>
        </section>
        <section className="block" aria-labelledby="h-llm">
          <h2 id="h-llm">
            Language model · 24h <span className={`tag ${llmHealth.tone}`}>{llmHealth.label}</span>
          </h2>
          {m.llm.degraded_turns_24h > 0 && (
            <Degraded>
              {formatCount(m.llm.degraded_turns_24h)} of {formatCount(m.llm.copilot_turns_24h)} answers
            </Degraded>
          )}
          <dl className="figures">
            <div>
              <dt>Calls</dt>
              <dd className="num">{formatCount(llm.calls)}</dd>
            </div>
            <div>
              <dt>Error rate</dt>
              <dd className={`num${shown(llm.error_rate, 0.05) ? ' bad' : ''}`}>{formatShare(llm.error_rate)}</dd>
            </div>
            <div>
              <dt>Tokens in / out</dt>
              <dd className="num">
                {formatCount(llm.input_tokens)} <span className="dim">/ {formatCount(llm.output_tokens)}</span>
              </dd>
            </div>
            <div>
              <dt>Cost</dt>
              <dd className="num">{formatUsd(llm.cost_usd)}</dd>
            </div>
            <div>
              <dt>Latency · p50 / p95</dt>
              <dd className="num">
                {ms(llm.p50_latency_ms)} <span className="dim">/ {ms(llm.p95_latency_ms)}</span>
              </dd>
            </div>
            <div>
              <dt>All time</dt>
              <dd className="num">
                {formatUsd(m.llm.all_time.cost_usd)} <span className="dim">/ {formatCount(m.llm.all_time.calls)} calls</span>
              </dd>
            </div>
          </dl>
        </section>
      </div>

      {m.complaints && <Complaints c={m.complaints} />}

      <div className="cols two">
        {/* 色は監査の記録と同じ: 人が調べる拒否は赤、守りが止めたものは注意 */}
        <Counts id="h-sec" title="Security events · 24h" rows={Object.entries(m.security_24h).map(([k, n]) => {
            // 鍵は「出来事:結果」(leakage_blocked:denied)。色は出来事の名前で決める
            const ev = k.split(':')[0]!;
            return [eventLabel(k), n, ev.includes('blocked') ? 'warn-text' : k.includes('denied') ? 'bad' : null] as [string, number, 'bad' | 'warn-text' | null];
          })} />
        {/* 止まった是正は赤、取り消しの依頼は注意(承認の画面と同じ言葉と色) */}
        <Counts id="h-adj" title="Adjustments" link="#/approvals" rows={adjRows} />
      </div>
    </>
  );
}

/** O4: 苦情が増えているか。前の同じ長さの期間と比べ、増えたサークル・プランを上に出す。 */
function Complaints({ c }: { c: NonNullable<OpsMetrics['complaints']> }) {
  const change = c.previous_total ? (c.total - c.previous_total) / c.previous_total : c.total ? 1 : 0;
  const rising = change >= 0.5 && c.total - c.previous_total >= 5;
  const max = Math.max(1, ...c.by_day.map((d) => d.count));
  // この期間の平均より大きく多い日だけを、注意の色にする(増えている週に全部の棒が黄色にならないように)
  const dayMean = c.total / Math.max(1, c.by_day.length);
  const rows = <T extends { count: number; previous: number }>(xs: T[]) => [...xs].sort((a, b) => b.count - b.previous - (a.count - a.previous)).slice(0, 5);
  return (
    <section className="block" aria-labelledby="h-cmp">
      <h2 id="h-cmp">
        Complaints · {c.days} days {rising && <span className="tag warn">Rising</span>}
      </h2>
      <div className="cols">
        <div>
          <dl className="figures">
            <div>
              <dt>Received</dt>
              <dd className="num">
                {formatCount(c.total)}{' '}
                <span className={`small ${rising ? 'warn-text' : 'dim'}`}>
                  {change > 0 ? '+' : ''}
                  {Math.round(change * 100)}% vs previous
                </span>
              </dd>
            </div>
          </dl>
          <div className="days" aria-label="Complaints per day">
            {c.by_day.map((d) => (
              <span key={d.day} title={`${d.day}: ${d.count}`} className={d.count > dayMean * 1.5 ? 'high' : undefined} style={{ height: `${(d.count / max) * 100}%` }} />
            ))}
          </div>
        </div>
        <ChangeTable title="By circle" rows={rows(c.by_circle).map((r) => ({ key: r.circle ?? '—', label: r.circle ?? 'Unknown', count: r.count, previous: r.previous }))} />
        <ChangeTable
          title="By plan"
          rows={rows(c.by_plan).map((r) => ({ key: r.plan ?? '—', label: r.plan ?? 'Unknown', href: r.plan ? `#/tariffs?plan=${encodeURIComponent(r.plan)}` : undefined, count: r.count, previous: r.previous }))}
        />
      </div>
    </section>
  );
}

function ChangeTable({ title, rows }: { title: string; rows: { key: string; label: string; href?: string; count: number; previous: number }[] }) {
  return (
    <div>
      <h3>{title}</h3>
      {rows.length === 0 ? (
        <p className="faint">—</p>
      ) : (
        <table className="rows narrow">
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <th scope="row" className="mono">
                  {r.href ? <a href={r.href}>{r.label}</a> : r.label}
                </th>
                <td className="r num">{formatCount(r.count)}</td>
                <td className="r num small">
                  <span className={r.count - r.previous >= 5 && r.count >= r.previous * 1.5 ? 'tag warn' : 'dim'}>
                    {r.count >= r.previous ? '+' : '−'}
                    {formatCount(Math.abs(r.count - r.previous))}
                    {r.previous > 0 && ` · ${r.count >= r.previous ? '+' : '−'}${Math.round((Math.abs(r.count - r.previous) / r.previous) * 100)}%`}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** 赤にするのは、閾値を超えたときだけ(少しのエラーを毎回赤にすると、本当の異常が埋もれる)。 */
const shown = (rate: number | null, limit = 0.01) => !!rate && rate > limit && formatShare(rate) !== '0.0%';


function Counts({ id, title, rows, link }: { id: string; title: string; rows: [string, number, 'bad' | 'warn-text' | null][]; link?: string }) {
  return (
    <section className="block" aria-labelledby={id}>
      <h2 id={id}>
        {title}
        {link && (
          <a className="small head-link" href={link}>
            Open
          </a>
        )}
      </h2>
      {rows.length === 0 ? (
        <p className="dim">None</p>
      ) : (
        <table className="rows narrow">
          <tbody>
            {rows.map(([label, n, tone]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td className={`r num${tone && n > 0 ? ` ${tone}` : ''}`}>{formatCount(n)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
