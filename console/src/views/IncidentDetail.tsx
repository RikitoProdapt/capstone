// インシデントの詳細。原因の順位と根拠、影響、アラーム、近い時刻の料金変更、是正の提案、copilot。
import { useState, type FormEvent } from 'react';
import type { AdjustmentKind, Alarm, Evidence, IncidentDetail } from '../api/types';
import { href, useAction, useApi, useAsync, useSession } from '../lib/app';
import {
  columnLabel,
  controlLabel,
  formatAmount,
  formatCount,
  formatNumber,
  formatScore,
  formatTime,
  kindLabel,
  measureLabel,
  since,
  statusLabel,
} from '../lib/format';
import { hasRole, requiredApprovals, roleLabel } from '../lib/logic';
import { Amount, Async, CauseMark, Empty, Est, InlineError, PageHead, SigChips } from '../components/bits';
import { CopilotPanel } from '../components/CopilotPanel';

export function IncidentDetailView({ id }: { id: string }) {
  const api = useApi();
  const state = useAsync((s) => api.incident(id, s), [id], 20_000);

  return (
    <>
      <p className="crumb">
        <a href={href('incidents')}>インシデント</a>
        <span aria-hidden="true"> / </span>
        <span className="mono">{id}</span>
      </p>
      <Async state={state}>
        {(inc) => (
          <div className="split">
            <div className="split-main">
              <PageHead
                title={inc.title}
                sub={
                  <>
                    <SigChips pairs={inc.signature} />
                    <span className="meta">
                      {statusLabel(inc.status)} ・ アラーム {formatCount(inc.alarm_count)} 件 ・ 最初のアラームから {since(inc.first_alarm_at)}
                    </span>
                  </>
                }
              />
              <Causes inc={inc} onChanged={state.reload} />
              <ImpactBlock inc={inc} />
              <Alarms alarms={inc.alarms} />
              <TariffChanges inc={inc} />
              {inc.restricted_notes !== undefined && (
                <section className="block" aria-labelledby="h-notes">
                  <h2 id="h-notes">
                    不正調査のメモ<span className="tag">不正調査の役割だけに表示</span>
                  </h2>
                  <p className="answer">{inc.restricted_notes || <span className="dim">メモはありません。</span>}</p>
                </section>
              )}
              <Propose inc={inc} />
            </div>
            <aside className="split-side" aria-label="このインシデントの Copilot">
              <h2>Copilot</h2>
              <CopilotPanel
                compact
                scopeType="incident"
                scopeId={inc.incident_id}
                suggestions={['原因と、その根拠は?', '影響を受けた加入者と金額は?', '直近 7 日の料金変更で、この異常に合うものは?']}
              />
            </aside>
          </div>
        )}
      </Async>
    </>
  );
}

function Causes({ inc, onChanged }: { inc: IncidentDetail; onChanged: () => void }) {
  const api = useApi();
  const { me } = useSession();
  const canConfirm = hasRole(me, 'ra_analyst', 'fraud_investigator');
  const confirm = useAction(async (cause: string) => {
    await api.confirmCause(inc.incident_id, cause);
    onChanged();
  });
  const max = inc.causes.reduce((m, c) => Math.max(m, c.score), 0) || 1;

  return (
    <section className="block" aria-labelledby="h-causes">
      <h2 id="h-causes">原因の順位</h2>
      {inc.causes.length === 0 ? (
        <Empty>まだ原因を順位づけできていません。</Empty>
      ) : (
        <ol className="causes">
          {inc.causes.map((c, i) => {
            const confirmed = inc.confirmed_cause === c.cause;
            return (
              <li key={c.cause}>
                <div className="cause-head">
                  <span className="num dim rank">{i + 1}</span>
                  <CauseMark cause={c.cause} />
                  <span className={`score c-${c.cause}`} aria-hidden="true">
                    <span style={{ width: `${(c.score / max) * 100}%` }} />
                  </span>
                  <span className="num">{formatScore(c.score)}</span>
                  {confirmed && <span className="tag">確定({inc.confirmed_by ?? '—'})</span>}
                  {canConfirm && !inc.confirmed_cause && (
                    <button type="button" className="btn quiet" disabled={confirm.busy} onClick={() => void confirm.run(c.cause)}>
                      この原因で確定
                    </button>
                  )}
                </div>
                <ul className="evidence">
                  {c.evidence.map((e, j) => (
                    <li key={j}>
                      {e.text}
                      <EvidenceMeta e={e} />
                    </li>
                  ))}
                  {c.evidence.length === 0 && <li className="dim">この原因を支える根拠はありません。</li>}
                </ul>
              </li>
            );
          })}
        </ol>
      )}
      <InlineError error={confirm.error} />
      {canConfirm && !inc.confirmed_cause && inc.causes.length > 0 && (
        <p className="dim small">確定すると、同じ特徴の苦情に反映され、次回からの順位づけに使われます。</p>
      )}
    </section>
  );
}

function EvidenceMeta({ e }: { e: Evidence }) {
  return (
    <>
      {e.ref_id && <span className="mono dim small"> {e.ref_id}</span>}
      {e.alarm_count > 0 && <span className="faint small"> ・ アラーム {formatCount(e.alarm_count)} 件</span>}
    </>
  );
}

function ImpactBlock({ inc }: { inc: IncidentDetail }) {
  const api = useApi();
  // 見出しの数字はインシデントに保存された値。専用の API からは、いま数え直した値と、加入者の一覧を取る。
  const fetched = useAsync((s) => api.impact(inc.incident_id, s), [inc.incident_id, inc.updated_at]);
  const im = fetched.data?.stored.subscribers || fetched.data?.stored.amount_over || fetched.data?.stored.amount_under ? fetched.data.stored : inc.impact;
  const live = fetched.data?.live ?? null;
  const top = fetched.data?.top_subscribers ?? [];
  const max = im.by_circle.reduce((m, c) => Math.max(m, c.amount_over + c.amount_under), 0) || 1;

  return (
    <section className="block" aria-labelledby="h-impact">
      <h2 id="h-impact">
        影響
        {im.estimated && <Est />}
      </h2>
      <dl className="figures">
        <div>
          <dt>加入者</dt>
          <dd className="num">{formatCount(im.subscribers)}</dd>
        </div>
        <div>
          <dt>取りすぎ(加入者に返す金額)</dt>
          <dd>
            <Amount value={im.amount_over} side="over" />
          </dd>
        </div>
        <div>
          <dt>取り漏れ(失った収益)</dt>
          <dd>
            <Amount value={im.amount_under} side="under" />
          </dd>
        </div>
      </dl>
      {im.estimated && im.estimate && (
        <p className="dim small">
          推定を含みます。検査結果から数えた分は 加入者 {formatCount(im.measured?.subscribers)}・取り漏れ {formatAmount(im.measured?.amount_under)}。
          届かなかった記録の分(見積もり)は 加入者 {formatCount(im.estimate.subscribers)}・取り漏れ {formatAmount(im.estimate.amount_under)}
          {im.estimate.missing_records > 0 && `・記録 ${formatCount(im.estimate.missing_records)} 件`}。ふだんの中央値との差から見積もっています。
        </p>
      )}
      {im.estimated && !im.estimate && <p className="dim small">推定を含みます。是正の対象は、提案の時点で記録から数え直します。</p>}
      {live && (
        <p className="dim small">
          いま記録から数え直した値: 加入者 {formatCount(live.subscribers)}・取りすぎ {formatAmount(live.amount_over)}・取り漏れ {formatAmount(live.amount_under)}
          {fetched.data?.computed_at && <span className="num">({formatTime(fetched.data.computed_at)} UTC)</span>}
        </p>
      )}
      {im.by_circle.length > 0 && (
        <table className="rows barlist">
          <caption className="sr-only">サークルごとの内訳</caption>
          <thead>
            <tr>
              <th scope="col">サークル</th>
              <th scope="col" className="bar-col">金額</th>
              <th scope="col" className="r">取りすぎ</th>
              <th scope="col" className="r">取り漏れ</th>
              <th scope="col" className="r">加入者</th>
            </tr>
          </thead>
          <tbody>
            {im.by_circle.map((c) => (
              <tr key={c.circle}>
                <th scope="row" className="mono">
                  {c.circle}
                </th>
                <td className="bar-col">
                  <span className="bar stack" aria-hidden="true">
                    <span className="over" style={{ width: `${(c.amount_over / max) * 100}%` }} />
                    <span className="under" style={{ width: `${(c.amount_under / max) * 100}%` }} />
                  </span>
                </td>
                <td className="r">
                  <Amount value={c.amount_over} side="over" />
                </td>
                <td className="r">
                  <Amount value={c.amount_under} side="under" />
                </td>
                <td className="r num">{formatCount(c.subscribers)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {top.length > 0 && (
        <>
          <h3>
            影響の大きい加入者
            <span className="dim">(全 {formatCount(fetched.data?.affected_total)} のうち上位 {top.length})</span>
          </h3>
          <table className="rows narrow">
            <thead>
              <tr>
                <th scope="col">加入者</th>
                <th scope="col" className="r">取りすぎ</th>
                <th scope="col" className="r">取り漏れ</th>
                <th scope="col" className="r">検査結果</th>
              </tr>
            </thead>
            <tbody>
              {top.map((t) => (
                <tr key={t.sub_token}>
                  <th scope="row">
                    <a className="mono" href={href('bill', t.sub_token)}>
                      {t.sub_token}
                    </a>
                  </th>
                  <td className="r">
                    <Amount value={t.amount_over} side="over" />
                  </td>
                  <td className="r">
                    <Amount value={t.amount_under} side="under" />
                  </td>
                  <td className="r num">{formatCount(t.findings)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}

function Alarms({ alarms }: { alarms: Alarm[] }) {
  const definite = alarms.filter((a) => a.side === 'definite');
  const degree = alarms.filter((a) => a.side === 'degree');
  return (
    <section className="block" aria-labelledby="h-alarms">
      <h2 id="h-alarms">アラーム</h2>
      {alarms.length === 0 && <Empty>このインシデントに結び付いたアラームはありません。</Empty>}
      {definite.length > 0 && (
        <>
          <h3>確定側(記録が規則に合わない)</h3>
          <table className="rows">
            <thead>
              <tr>
                <th scope="col">検査</th>
                <th scope="col">時間帯(UTC)</th>
                <th scope="col" className="r">件数</th>
                <th scope="col" className="r">加入者(概数)</th>
                <th scope="col" className="r">取りすぎ</th>
                <th scope="col" className="r">取り漏れ</th>
                <th scope="col">記録の例</th>
              </tr>
            </thead>
            <tbody>
              {definite.map((a) => (
                <tr key={a.alarm_id} className={a.status === 'cleared' ? 'cleared' : undefined}>
                  <th scope="row">
                    {controlLabel(a.control)}
                    <div className="mono dim small">{a.control}</div>
                  </th>
                  <td className="num">{formatTime(a.bucket_start)}</td>
                  <td className="r num">{formatCount(a.count)}</td>
                  <td className="r num">{formatCount(a.subscribers)}</td>
                  <td className="r">
                    <Amount value={a.amount_over} side="over" />
                  </td>
                  <td className="r">
                    <Amount value={a.amount_under} side="under" />
                  </td>
                  <td className="mono dim small">{a.sample_refs.slice(0, 3).join(' ') || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {degree.length > 0 && (
        <>
          <h3>程度側(量がふだんと違う)</h3>
          <ul className="degree">
            {degree.map((a) => {
              const d = a.degree;
              if (!d) return null;
              return (
                <li key={a.alarm_id}>
                  <p>
                    <strong>{measureLabel(d.measure)}</strong> が、この場所自身の過去の範囲の外にあります。
                    <span className="dim"> 続けて {formatCount(d.observations)} 回特定 ・ {formatTime(a.bucket_start)} UTC</span>
                  </p>
                  <p className="num">
                    いま {formatNumber(d.now)}
                    <span className="dim">
                      {' '}
                      ・ ふだんの中央値 {formatNumber(d.usual_median)} ・ 範囲 {formatNumber(d.usual_min)}〜{formatNumber(d.usual_max)} ・ 全体の差に占める割合{' '}
                      {Math.round(d.share * 100)}%
                    </span>
                  </p>
                  <ol className="path" aria-label="場所を絞った順">
                    <li className="dim">全体</li>
                    {d.path.map((p) => (
                      <li key={p.column + p.value}>
                        <span className="dim">{columnLabel(p.column)}</span> <span className="mono">{p.value}</span>
                      </li>
                    ))}
                  </ol>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}

function TariffChanges({ inc }: { inc: IncidentDetail }) {
  const api = useApi();
  const state = useAsync((s) => api.tariffChanges(7, s), []);
  const first = Date.parse(inc.first_alarm_at);
  const KIND: Record<string, string> = { document: '文書の改版', config_release: '設定の配布', rollback: '巻き戻し' };
  const sigTariff = inc.signature.find((p) => p.column === 'tariff_id')?.value;

  return (
    <section className="block" aria-labelledby="h-tariff">
      <h2 id="h-tariff">近い時刻の料金変更</h2>
      <p className="dim small">直近 7 日。最初のアラームとの時間差を添えています。</p>
      <Async state={state} isEmpty={(d) => d.length === 0} empty="直近 7 日に料金の変更はありません。">
        {(list) => (
          <table className="rows">
            <thead>
              <tr>
                <th scope="col">タリフ</th>
                <th scope="col">種類</th>
                <th scope="col">版</th>
                <th scope="col">時刻(UTC)</th>
                <th scope="col">最初のアラームとの差</th>
                <th scope="col">出どころ</th>
              </tr>
            </thead>
            <tbody>
              {[...list]
                .sort((a, b) => Math.abs(Date.parse(a.changed_at) - first) - Math.abs(Date.parse(b.changed_at) - first))
                .map((t) => {
                  const diffMin = Math.round((first - Date.parse(t.changed_at)) / 60000);
                  return (
                    <tr key={t.change_id + t.tariff_id + t.version}>
                      <th scope="row" className="mono">
                        {t.tariff_id}
                        {t.tariff_name && <span className="dim"> {t.tariff_name}</span>}
                        {sigTariff === t.tariff_id && <span className="tag">このインシデントのタリフ</span>}
                      </th>
                      <td className="nw">{KIND[t.kind] ?? t.kind}</td>
                      <td className="mono">{t.version}</td>
                      <td className="num">{formatTime(t.changed_at)}</td>
                      <td className="num">
                        {Number.isFinite(diffMin) ? (diffMin >= 0 ? `${formatSpan(diffMin)}前` : `${formatSpan(-diffMin)}後`) : '—'}
                      </td>
                      <td className="mono dim small">{t.source}</td>
                    </tr>
                  );
                })}
            </tbody>
          </table>
        )}
      </Async>
    </section>
  );
}

function formatSpan(min: number): string {
  if (min < 60) return `${min}分`;
  if (min < 2880) return `${Math.floor(min / 60)}時間${min % 60 ? `${min % 60}分` : ''}`;
  return `${Math.floor(min / 1440)}日`;
}

function Propose({ inc }: { inc: IncidentDetail }) {
  const api = useApi();
  const { me } = useSession();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<AdjustmentKind>('credit');
  const [amount, setAmount] = useState('');
  const [toVersion, setToVersion] = useState('');
  const [usageDate, setUsageDate] = useState('');
  const [reason, setReason] = useState('');
  const [plan, setPlan] = useState('');
  const [doneId, setDoneId] = useState<string | null>(null);
  const sig = Object.fromEntries(inc.signature.map((p) => [p.column, p.value]));

  const [mode, setMode] = useState<'fixed' | 'overcharged'>('overcharged');

  const submit = useAction(async () => {
    // 根拠は、このインシデントと、最有力の原因に付いた根拠(出典があるもの)を添える。
    const evidence = [
      { type: 'incident', ref: inc.incident_id, note: inc.title.slice(0, 500) },
      ...(inc.causes[0]?.evidence ?? [])
        .filter((e) => e.ref_id)
        .slice(0, 8)
        .map((e) => ({ type: /^[a-z_]+$/.test(e.ref_type ?? '') ? e.ref_type! : 'record', ref: e.ref_id!.slice(0, 200), note: e.text.slice(0, 500) })),
    ];
    const base = { incident_id: inc.incident_id, reason: reason.trim(), rollback_plan: plan.trim(), evidence };
    const a = await api.propose(
      kind === 'credit'
        ? { ...base, kind, scope: 'bulk', amount_mode: mode, ...(mode === 'fixed' ? { amount: Number(amount) } : {}) }
        : kind === 'tariff_rollback'
          ? { ...base, kind, scope: 'bulk', tariff_id: sig.tariff_id, to_version: toVersion.trim() }
          : { ...base, kind, scope: 'single', partner_id: sig.partner_id, usage_date: usageDate },
    );
    setDoneId(a.adjustment_id);
    setOpen(false);
  });

  if (!hasRole(me, 'ra_analyst', 'fraud_investigator') && inc.adjustments.length === 0) return null;
  const canPropose = hasRole(me, 'ra_analyst', 'fraud_investigator');
  const amt = Number(amount);
  const total = kind === 'credit' ? (mode === 'overcharged' ? inc.impact.amount_over : amt > 0 ? amt * inc.impact.subscribers : null) : null;
  const needs = requiredApprovals(kind, kind === 'settlement_hold' ? 'single' : 'bulk');

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void submit.run();
  }

  return (
    <section className="block" aria-labelledby="h-propose">
      <h2 id="h-propose">是正</h2>
      {inc.adjustments.length > 0 && (
        <ul className="linked">
          {inc.adjustments.map((a) => (
            <li key={a.adjustment_id}>
              <a href={`#/approvals?id=${encodeURIComponent(a.adjustment_id)}`}>
                {kindLabel(a.kind)}({a.scope === 'bulk' ? '一括' : '単発'})
              </a>
              <span className="tag">{statusLabel(a.status)}</span>
              <span className="dim small num">
                {' '}
                {a.kind === 'credit' && `${formatCount(a.subscriber_count)} 加入者 ・ ${formatAmount(a.total_amount)} ・ `}
                <span className="mono">{a.requested_by}</span> ・ {formatTime(a.created_at)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {doneId && (
        <p role="status">
          提案を出しました。承認されるまで何も実行されません。 <a href={`#/approvals?id=${encodeURIComponent(doneId)}`}>承認待ちで見る</a>
        </p>
      )}
      {!canPropose ? null : !open ? (
        <button type="button" className="btn" onClick={() => setOpen(true)}>
          是正を提案
        </button>
      ) : (
        <form className="form wide" onSubmit={onSubmit}>
          <fieldset>
            <legend>種類</legend>
            {(['credit', 'tariff_rollback', 'settlement_hold'] as const).map((k) => {
              // 巻き戻しはタリフ、保留は相手先が、このインシデントの特徴に入っているときだけ選べる。
              const missing = k === 'tariff_rollback' ? !sig.tariff_id : k === 'settlement_hold' ? !sig.partner_id : false;
              return (
                <label key={k} className={`radio${missing ? ' dim' : ''}`}>
                  <input type="radio" name="kind" checked={kind === k} disabled={missing} onChange={() => setKind(k)} />
                  {kindLabel(k)}
                  {k === 'credit' && '(このインシデントで取りすぎた加入者すべて)'}
                  {missing && (k === 'tariff_rollback' ? '(このインシデントはタリフに絞られていません)' : '(このインシデントは相手先に絞られていません)')}
                </label>
              );
            })}
          </fieldset>
          {kind === 'credit' && (
            <>
              <fieldset>
                <legend>金額の決め方</legend>
                <label className="radio">
                  <input type="radio" name="mode" checked={mode === 'overcharged'} onChange={() => setMode('overcharged')} />
                  取りすぎた額をそのまま返す(加入者ごとに記録から計算)
                </label>
                <label className="radio">
                  <input type="radio" name="mode" checked={mode === 'fixed'} onChange={() => setMode('fixed')} />
                  全員に同じ額
                </label>
              </fieldset>
              {mode === 'fixed' && (
                <label>
                  1 加入者あたりの金額(₹)
                  <input type="number" min="0.01" max="100000" step="0.01" inputMode="decimal" required value={amount} onChange={(e) => setAmount(e.target.value)} />
                </label>
              )}
              <p className="dim small">
                対象 {formatCount(inc.impact.subscribers)} 加入者{inc.impact.estimated && '(推定)'}
                {total !== null && ` ・ 合計の見込み ${formatAmount(total)}`}。対象と金額は、提案の時点でサーバーが記録から数え直します。
              </p>
            </>
          )}
          {kind === 'tariff_rollback' && (
            <label>
              戻す先の版({sig.tariff_id ?? 'タリフ不明'})
              <input required value={toVersion} onChange={(e) => setToVersion(e.target.value)} maxLength={32} pattern="[A-Za-z0-9_.\-]{1,32}" />
            </label>
          )}
          {kind === 'settlement_hold' && (
            <label>
              保留する利用日({sig.partner_id ?? '相手先不明'})
              <input type="date" required value={usageDate} onChange={(e) => setUsageDate(e.target.value)} />
            </label>
          )}
          <label>
            理由
            <textarea required rows={2} minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <label>
            戻し方(問題が起きたときの手順)
            <textarea required rows={2} minLength={10} maxLength={1000} value={plan} onChange={(e) => setPlan(e.target.value)} />
          </label>
          <p className="dim small">
            承認に要る役割: {needs.map(roleLabel).join(' と ')}。提案した本人は承認できません。この提案は監査記録に残ります。
          </p>
          <InlineError error={submit.error} />
          <div className="actions">
            <button type="submit" className="btn primary" disabled={submit.busy}>
              {submit.busy ? '送っています' : '提案を出す'}
            </button>
            <button type="button" className="btn quiet" onClick={() => setOpen(false)}>
              やめる
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
