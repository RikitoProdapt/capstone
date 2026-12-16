// 承認。承認者が「根拠は十分か、承認するか」を決める画面。人の手を待っているものと、済んだものに分ける。
// 1件の中で下す判断(console/WORKFLOWS.md): P2 承認・却下、P3 実行の結果、P4 やり直し、P5 取り消しの依頼、P6 取り消しの承認・却下。
import { useMemo, useState } from 'react';
import type { Adjustment, AdjustmentItem, Incident, Me, TariffChange, TariffDocument } from '../api/types';
import type { AdjustmentAction } from '../api/endpoints';
import { href, useAction, useApi, useAsync, useSession } from '../lib/app';
import { causeLabel, formatAmount, formatCount, formatDuration, formatTime, kindLabel, since, statusLabel, statusTag } from '../lib/format';
import { approveGate, awaitsPeople, canRetry, canReverse, hasRole, reversalGate, roleLabel, satisfies, statusTimeline, visibleViews } from '../lib/logic';
import { Async, InlineError, PageHead, Target } from '../components/bits';
import { PagedList, exportCsv } from '../components/PagedList';

const RECON: Record<string, string> = {
  items_done: 'done',
  items_failed: 'failed',
  items_held: 'held',
  amount_credited: 'credited',
  mismatched: 'mismatched',
  actual_version: 'live version',
  previous_version: 'previous version',
};
// やり直しても直らない失敗(記録を直すか、取り消す)
const PERMANENT = new Set(['ocs_not_found', 'not_in_vault', 'no_credit_ref', 'ocs_rejected']);
// 対象が失敗した理由(item の failure.reason)
const FAIL_REASON: Record<string, string> = {
  not_in_vault: 'number not in vault',
  ocs_not_found: 'OCS: subscriber not found',
  ocs_conflict: 'OCS: conflicting balance',
  ocs_rejected: 'OCS: rejected',
  ocs_refused: 'OCS: refused',
  no_credit_ref: 'no credit reference',
  unknown: 'unknown',
};
const ITEM_STATE = { pending: 'Pending', done: 'Done', failed: 'Failed', held: 'Held', reversed: 'Reversed' } as const;
// 台帳で今の持ち主を確かめられず、送らなかった理由
const HELD_REASON: Record<string, string> = {
  deactivated: 'number deactivated',
  holder_changed: 'holder may have changed',
  not_in_ledger: 'not in ledger',
};

export function Approvals({ focus }: { focus: string | null }) {
  const api = useApi();
  const state = useAsync((s) => api.adjustments(s), [], 20_000);
  const all = useMemo(() => [...(state.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)), [state.data]);
  const focused = all.find((a) => a.adjustment_id === focus);
  const [tab, setTab] = useState<'pending' | 'done' | null>(null);
  const current = tab ?? (focused && !awaitsPeople(focused) ? 'done' : 'pending');
  const { me } = useSession();
  // 是正の元のインシデントの影響(料金の巻き戻しと保留にも、規模を同じ場所に出す)。読めない役割は出さない
  const seesIncidents = hasRole(me, 'ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance');
  const incidents = useAsync((s) => (seesIncidents ? api.incidents(s) : Promise.resolve([] as Incident[])), [seesIncidents]);
  const needsChanges = all.some((a) => a.kind === 'tariff_rollback');
  const changes = useAsync((s) => (needsChanges ? api.tariffChanges(30, s) : Promise.resolve([] as TariffChange[])), [needsChanges]);
  // 巻き戻すタリフの文書の料率(戻る先が文書どおりかを、承認する場所で確かめる)
  const rollbackTariffs = useMemo(
    () => [...new Set(all.filter((a) => a.kind === 'tariff_rollback').map((a) => String((a.params as Record<string, unknown>).tariff_id ?? '')).filter(Boolean))],
    [all],
  );
  const docs = useAsync(
    (s) => Promise.all(rollbackTariffs.map((t) => api.tariffDocument(t, {}, s).catch(() => null))),
    [rollbackTariffs.join(',')],
  );
  const firstAlarmOf = useMemo(() => new Map((incidents.data ?? []).map((i) => [i.incident_id, i.first_alarm_at])), [incidents.data]);
  const impactOf = useMemo(() => new Map((incidents.data ?? []).map((i) => [i.incident_id, i.impact])), [incidents.data]);
  const incidentOf = useMemo(() => new Map((incidents.data ?? []).map((i) => [i.incident_id, i])), [incidents.data]);
  const list = all.filter((a) => (current === 'pending' ? awaitsPeople(a) : !awaitsPeople(a)));
  // Open は「自分の番」を先に。ほかの人を待っているものは畳む
  // 自分の番の中では、止まった実行(要確認・失敗)を先に
  // 止まった実行(要確認・失敗)は、役割を問わず先頭の「Needs attention」に(赤の札と区分けを食い違わせない)
  const isStuck = (a: Adjustment) => a.needs_attention || a.status === 'failed';
  const attention = current === 'pending' ? list.filter(isStuck) : [];
  const mine = current === 'pending' ? list.filter((a) => !isStuck(a) && myTurn(a, me)) : list;
  // 主の操作は、そのまま進めてよいカードへ(元の原因が未確定の承認は、先頭でも主にしない)
  const unconfirmed = (a: Adjustment) => {
    const src = a.incident_id ? incidentOf.get(a.incident_id) : undefined;
    return a.status === 'proposed' && !!src && !src.confirmed_cause && src.causes.length > 0;
  };
  const candidates = [...attention, ...mine];
  const leadId = (candidates.find((a) => hasPrimary(a, me) && !unconfirmed(a)) ?? candidates.find((a) => hasPrimary(a, me)))?.adjustment_id;
  const leadFirst = (x: Adjustment, y: Adjustment) => (y.adjustment_id === (focus ?? leadId) ? 1 : 0) - (x.adjustment_id === (focus ?? leadId) ? 1 : 0);
  mine.sort(leadFirst);
  attention.sort(leadFirst);
  // ほかを待つものも、急ぎの順(要確認・失敗 → 取り消しの依頼 → 承認待ち → 実行中)
  const urgency = (a: Adjustment) => (a.needs_attention || a.status === 'failed' ? 0 : a.reversal?.state === 'requested' ? 1 : a.status === 'proposed' ? 2 : 3);
  const waiting = current === 'pending' ? list.filter((a) => !isStuck(a) && !myTurn(a, me)).sort((x, y) => urgency(x) - urgency(y)) : [];
  const counts = { pending: all.filter(awaitsPeople).length, done: all.filter((a) => !awaitsPeople(a)).length };

  return (
    <>
      <PageHead
        title="Approvals"
        right={
          <div className="segmented" role="tablist" aria-label="Status">
            {(['pending', 'done'] as const).map((k) => (
              <button key={k} type="button" role="tab" aria-selected={current === k} className={current === k ? 'on' : ''} onClick={() => setTab(k)}>
                {k === 'pending' ? 'Open' : 'Done'} <span className="num">{formatCount(counts[k])}</span>
              </button>
            ))}
          </div>
        }
      />
      <Async state={state} isEmpty={() => list.length === 0} empty={current === 'pending' ? 'Nothing waiting' : 'None'}>
        {() => (
          <>
            {attention.length > 0 && (
              <>
                <h2 className="group-label attn">
                  Needs attention <span className="num">{formatCount(attention.length)}</span>
                </h2>
                <ul className="proposals">
                  {attention.map((a) => (
                    <Proposal
                      key={a.adjustment_id}
                      a={a}
                      impact={a.incident_id ? impactOf.get(a.incident_id) : undefined}
                      source={a.incident_id ? incidentOf.get(a.incident_id) : undefined}
                      focused={a.adjustment_id === focus}
                      lead={focus ? a.adjustment_id === focus : a.adjustment_id === leadId}
                      compact={focus ? a.adjustment_id !== focus : a.adjustment_id !== leadId && !hasPrimary(a, me)}
                      onChanged={state.reload}
                    />
                  ))}
                </ul>
              </>
            )}
            {current === 'pending' && mine.length > 0 && (
              <h2 className="group-label">
                Your turn <span className="num">{formatCount(mine.length)}</span>
              </h2>
            )}
            {mine.length > 0 ? (
              <ul className="proposals">
                {mine.map((a) => (
                  <Proposal
                    key={a.adjustment_id}
                    a={a}
                    impact={a.incident_id ? impactOf.get(a.incident_id) : undefined}
                    source={a.incident_id ? incidentOf.get(a.incident_id) : undefined}
                    release={rolloutOf(a, changes.data ?? [], firstAlarmOf)}
                    doc={(docs.data ?? []).find((d) => d && d.tariff_id === String((a.params as Record<string, unknown>).tariff_id ?? '')) ?? undefined}
                    focused={a.adjustment_id === focus}
                    lead={focus ? a.adjustment_id === focus : a.adjustment_id === leadId}
                    compact={focus ? a.adjustment_id !== focus : a.adjustment_id !== leadId && !hasPrimary(a, me)}
                    onChanged={state.reload}
                  />
                ))}
              </ul>
            ) : (
              <>
                <h2 className="group-label">
                  Your turn <span className="num">0</span>
                </h2>
                <section className="block">
                  <p className="dim">Nothing for you right now</p>
                </section>
              </>
            )}
            {waiting.length > 0 && (
              <>
                <h2 className="group-label">Waiting on others <span className="num">{formatCount(waiting.length)}</span></h2>
                <ul className="proposals">
                  {waiting.map((a) => (
                    <Proposal key={a.adjustment_id} a={a} impact={a.incident_id ? impactOf.get(a.incident_id) : undefined} source={a.incident_id ? incidentOf.get(a.incident_id) : undefined} release={rolloutOf(a, changes.data ?? [], firstAlarmOf)} doc={(docs.data ?? []).find((d) => d && d.tariff_id === String((a.params as Record<string, unknown>).tariff_id ?? '')) ?? undefined} focused={a.adjustment_id === focus} compact onChanged={state.reload} />
                  ))}
                </ul>
              </>
            )}
          </>
        )}
      </Async>
    </>
  );
}

/** 料金の巻き戻し: 戻す前の版(いちばん新しい設定の配布)と、それが最初のアラームの何秒前か。 */
type Release = { tariff: string; version: string; at: string; beforeAlarm: number | null };
function rolloutOf(a: Adjustment, changes: TariffChange[], firstAlarm: Map<string, string>): Release | undefined {
  if (a.kind !== 'tariff_rollback') return undefined;
  const tariff = String((a.params as Record<string, unknown>).tariff_id ?? '');
  const last = changes
    .filter((c) => c.tariff_id === tariff && c.kind !== 'document')
    .sort((x, y) => y.changed_at.localeCompare(x.changed_at))[0];
  if (!last) return undefined;
  const alarm = a.incident_id ? firstAlarm.get(a.incident_id) : undefined;
  return { tariff, version: last.version, at: last.changed_at, beforeAlarm: alarm ? (Date.parse(alarm) - Date.parse(last.changed_at)) / 1000 : null };
}

/** やり直しで直る見込みのある件数と、やり直しても同じ結果になる件数(番号が無い、加入者が見つからない)。 */
function retryCounts(a: Adjustment): { stuckPermanent: number; retryable: number } {
  const stuckPermanent = Object.entries(a.item_issues.failed).filter(([r]) => PERMANENT.has(r)).reduce((n, [, c]) => n + c, 0);
  return { stuckPermanent, retryable: Math.max(0, a.item_states.failed + a.item_states.held - stuckPermanent) };
}

/** 画面の主の操作(塗りのボタン)を持てるか。持てるカードの先頭に塗りを渡す。 */
/** やり直しでは直らない失敗が残っていて、それを記録の担当へ回すのは提案した人。 */
function handsOffFailures(a: Adjustment, me: Me): boolean {
  return (a.needs_attention || a.status === 'failed') && retryCounts(a).retryable === 0 && retryCounts(a).stuckPermanent > 0 && a.requested_by === me.user_id;
}

function hasPrimary(a: Adjustment, me: Me): boolean {
  return (
    approveGate(a, me).allowed ||
    (canRetry(a, me) && retryCounts(a).retryable > 0) ||
    (a.reversal?.state === 'requested' && reversalGate(a, me).allowed) ||
    handsOffFailures(a, me)
  );
}

/** 自分が手を動かす番か(承認・やり直し・取り消しの承認)。並べる順と、畳むかどうかに使う。 */
function myTurn(a: Adjustment, me: Me): boolean {
  return hasPrimary(a, me);
}

/** ほかの人を待っている理由(畳んだ行に出す)。 */
function waitingFor(a: Adjustment, me: Me): string {
  if (handsOffFailures(a, me)) return 'Send failed items to records';
  if (approveGate(a, me).allowed) return 'Your approval';
  if (a.reversal?.state === 'requested' && reversalGate(a, me).allowed) return 'Your reversal decision';
  if (canRetry(a, me) && retryCounts(a).retryable > 0) return 'Retry is possible';
  if (a.reversal?.state === 'requested') return `Reversal waits for ${a.reversal.required_approvals.map(roleLabel).join(', ')}`;
  if ((a.needs_attention || a.status === 'failed') && retryCounts(a).retryable === 0) return `${formatCount(retryCounts(a).stuckPermanent)} cannot be fixed by retrying`;
  if (a.needs_attention || a.status === 'failed') return 'Waiting for an approver to retry';
  const gate = approveGate(a, me);
  if (gate.reason) return gate.reason;
  if (a.status === 'approved') return 'Executing';
  return `Waiting for ${a.missing_approvals.map(roleLabel).join(', ') || 'execution'}`;
}

// lead: 画面の主な操作を持つカード(塗りのボタンは画面に1つ)
function Proposal({
  a,
  impact,
  source,
  release,
  doc,
  focused,
  compact = false,
  lead = false,
  onChanged,
}: {
  a: Adjustment;
  impact?: Incident['impact'];
  source?: Incident;
  release?: Release;
  doc?: TariffDocument;
  focused: boolean;
  compact?: boolean;
  lead?: boolean;
  onChanged: () => void;
}) {
  const { me } = useSession();
  // 人が開け閉めするまでは、主役かどうかに従う(インシデントの情報が後から届くと主役が替わる)
  const [userOpen, setOpen] = useState<boolean | null>(null);
  const open = userOpen ?? (!compact || !!focused);
  const [showItems, setShowItems] = useState(false);
  const [reversing, setReversing] = useState(false);
  const api = useApi();
  // 直らない失敗を、一覧を開かずに書き出す(記録の担当へ渡す)
  const exportFailed = useAction(() =>
    exportCsv(
      (after, limit, s) => api.adjustmentItems(a.adjustment_id, after, limit, s, 'failed'),
      {
        header: ['sub_token', 'amount', 'failure_reason', 'http_status'],
        line: (it: AdjustmentItem) => [it.sub_token, it.amount, it.failure?.reason ?? '', it.failure?.http_status ?? ''],
      },
      `adjustment-${a.adjustment_id}-failed.csv`,
    ),
  );
  const headId = `adj-${a.adjustment_id}`;
  const items = a.item_states;
  const scale =
    a.kind === 'credit'
      ? { label: 'Total credit', amount: a.total_amount, subs: a.subscriber_count }
      : impact
        ? { label: 'Incident impact', amount: impact.amount_over + impact.amount_under, subs: impact.subscribers }
        : null;
  const { stuckPermanent, retryable } = retryCounts(a);
  const hasItems = items.done > 0 || items.failed > 0 || items.pending > 0 || items.held > 0 || items.reversed > 0;

  return (
    <li className={`proposal${focused ? ' focused' : ''}${a.needs_attention || a.status === 'failed' ? ' alert' : ''}${open ? '' : ' compact'}`} aria-labelledby={headId}>
      <div className="proposal-head">
        <h2 id={headId}>
          {kindLabel(a.kind)}
          <span className="tag">{a.scope === 'bulk' ? 'Bulk' : 'Single'}</span>
          {a.status === 'failed' && <span className={statusTag('failed')}>Failed</span>}
          {a.needs_attention && <span className={statusTag('needs_attention')}>Needs attention</span>}
          {a.reversal && <span className="tag warn">{a.reversal.state === 'approved' ? 'Reversing' : 'Reversal requested'}</span>}
        </h2>
        <ol className="steps" aria-label="Progress">
          {statusTimeline(a.status === 'failed' ? 'approved' : a.status).map((s) => (
            <li key={s.key} className={s.state === 'current' && (a.needs_attention || a.status === 'failed') ? 'current alert' : s.state} aria-current={s.state === 'current' ? 'step' : undefined}>
              {statusLabel(s.key)}
            </li>
          ))}
          {a.reversal && (
            <li className="current warn" aria-current="step">
              {a.kind === 'settlement_hold' ? 'Release' : 'Reversal'}
            </li>
          )}
        </ol>
      </div>
      <p className="target">
        <Target a={a} linkSub={visibleViews(me).includes('bill')} />
      </p>
      {release && (
        <p className="small num">
          <span className="tag">
            {release.tariff} {release.version} released {formatTime(release.at)}
            {release.beforeAlarm !== null && release.beforeAlarm >= 0 && ` · ${formatDuration(release.beforeAlarm)} before the first alarm`}
          </span>{' '}
          <a href={`#/tariffs?plan=${encodeURIComponent(release.tariff)}`}>Tariff changes</a>
        </p>
      )}
      {doc && doc.rates.length > 0 && (
        <p className="small num">
          <span className="dim">Document {doc.source_doc ?? `v${doc.version}`}:</span>{' '}
          {doc.rates
            .filter((r) => r.price_per_unit > 0)
            .map((r) => `${r.service} ${r.rating_group} ${formatAmount(r.price_per_unit)}/${r.unit}`)
            .join(' · ')}{' '}
          <a href={`#/tariffs/${encodeURIComponent(doc.tariff_id)}?version=${encodeURIComponent(doc.version)}`}>Open document</a>
        </p>
      )}
      {!open ? (
        <p className="compact-line">
          {/* 止まっているものは赤い札にし、開かずに失敗した対象へ進めるようにする */}
          {awaitsPeople(a) ? (
            <span className={`tag${a.needs_attention || a.status === 'failed' ? ' attn' : myTurn(a, me) ? ' active' : ''}`}>{waitingFor(a, me)}</span>
          ) : (
            <span className={statusTag(a.status)}>{statusLabel(a.status)}</span>
          )}
          {a.status === 'proposed' && a.missing_approvals.length > 0 && !approveGate(a, me).allowed && (
            <span className="tag active">Needs {a.missing_approvals.map(roleLabel).join(', ')}</span>
          )}
          {a.status === 'proposed' && source && !source.confirmed_cause && source.causes.length > 0 && (
            <span className="tag warn">Cause not confirmed</span>
          )}
          {(a.needs_attention || a.status === 'failed') && (
            <button
              type="button"
              className="btn small-btn"
              onClick={() => {
                setOpen(true);
                setShowItems(true);
              }}
            >
              Show failed items
            </button>
          )}
          {/* 額は、開いたときと同じ規則で選び、何の額かを名前で添える */}
          {a.total_amount > 0 ? (
            <>
              <span className="num">
                <span className="dim small">{a.kind === 'credit' ? 'Total credit' : 'Amount'}</span> {formatAmount(a.total_amount)}
                {a.kind === 'credit' && a.subscriber_count > 1 && <span className="dim small"> · {formatCount(a.subscriber_count)} subs</span>}
              </span>
              {/* どの種類でも、元のインシデントの影響額を同じ色で並べる(定額と1人あたりの取りすぎを比べる材料) */}
              {impact && impact.amount_over > 0 && a.scope !== 'single' && (
                <span className="num">
                  <span className="dim small">Incident overcharge</span> <span className="over">{formatAmount(impact.amount_over)}</span>
                </span>
              )}
            </>
          ) : (
            scale && (
              <span className="num">
                <span className="dim small">Incident impact</span>{' '}
                <span className={impact && impact.amount_under === 0 ? 'over' : impact && impact.amount_over === 0 ? 'under' : undefined}>{formatAmount(scale.amount)}</span>
              </span>
            )
          )}
          {/* 畳んだままでも、元のインシデントへ移れる(終わった件をたどる) */}
          {a.incident_id &&
            (visibleViews(me).includes('incidents') ? (
              <a className="mono small" href={href('incidents', a.incident_id)}>
                {a.incident_id}
              </a>
            ) : (
              <span className="mono small">{a.incident_id}</span>
            ))}
          <span className="dim small num">
            {a.requested_by} · {awaitsPeople(a) ? `waiting ${since(a.created_at)}` : formatTime(a.updated_at ?? a.created_at)}
          </span>
          <button type="button" className="btn quiet small-btn details-link" onClick={() => setOpen(true)}>
            Details
          </button>
        </p>
      ) : (
      <>
      <dl className="figures">
        {(a.kind === 'credit' || a.subscriber_count > 0) && (
          <div>
            <dt>Subscribers</dt>
            <dd className="num">
              {formatCount(a.subscriber_count)}{' '}
              {a.subscriber_count > 0 && (
                <button type="button" className="btn quiet small-btn" aria-expanded={showItems} onClick={() => setShowItems(!showItems)}>
                  {showItems ? 'Hide list' : 'View list'}
                </button>
              )}
            </dd>
          </div>
        )}
        {a.kind === 'credit' || a.total_amount > 0 ? (
          <>
            <div>
              <dt>{a.kind === 'credit' ? 'Total credit' : 'Amount'}</dt>
              <dd className="num">{formatAmount(a.total_amount)}</dd>
            </div>
            {a.kind === 'credit' && a.scope === 'bulk' && impact && (
              <div>
                <dt>Incident overcharge</dt>
                <dd className="num">
                  <span className="over">{formatAmount(impact.amount_over)}</span> <span className="dim small">· {formatCount(impact.subscribers)} subscribers</span>
                </dd>
              </div>
            )}
          </>
        ) : (
          scale && (
            <div>
              <dt>Incident impact</dt>
              <dd className="num">
                {impact && impact.amount_over > 0 && <span className="over">{formatAmount(impact.amount_over)}</span>}
                {impact && impact.amount_over > 0 && impact.amount_under > 0 && ' + '}
                {impact && impact.amount_under > 0 && <span className="under">{formatAmount(impact.amount_under)}</span>}{' '}
                <span className="dim small">· {formatCount(scale.subs)} subscribers</span>
              </dd>
            </div>
          )
        )}
        <div>
          <dt>Requested by</dt>
          <dd className="mono">{a.requested_by}</dd>
        </div>
        <div>
          <dt>Requested (UTC)</dt>
          <dd className="num">{formatTime(a.created_at)}</dd>
        </div>
        {a.incident_id && (
          <div>
            <dt>Incident</dt>
            <dd>
              <a className="mono" href={href('incidents', a.incident_id)}>
                {a.incident_id}
              </a>
              {source &&
                (source.confirmed_cause ? (
                  <span className="tag ok">Cause confirmed · {causeLabel(source.confirmed_cause)}</span>
                ) : source.causes[0] ? (
                  <span className="tag warn">Cause not confirmed · likely {causeLabel(source.causes[0].cause)}</span>
                ) : null)}
            </dd>
          </div>
        )}
      </dl>
      {(hasItems || a.reconciliation || a.failure) && (
        <div className="exec-row" aria-label="Execution">
          {hasItems && (
            <>
              <span className="tag ok">Done {formatCount(items.done)}</span>
              {items.failed > 0 &&
                (Object.keys(a.item_issues.failed).length ? (
                  Object.entries(a.item_issues.failed).map(([r, n]) => (
                    <span key={r} className="tag attn">
                      Failed {formatCount(n)} · {FAIL_REASON[r] ?? r}
                    </span>
                  ))
                ) : (
                  <span className="tag attn">Failed {formatCount(items.failed)}</span>
                ))}
              {items.held > 0 && <span className="tag warn">Held {formatCount(items.held)}</span>}
              {items.pending > 0 && <span className="tag">Pending {formatCount(items.pending)}</span>}
              {items.reversed > 0 && <span className="tag">Reversed {formatCount(items.reversed)}</span>}
            </>
          )}
          {a.reconciliation && (
            <>
              {a.reconciliation.clean === false ? <span className="tag attn">Mismatch</span> : a.reconciliation.clean === true ? <span className="tag ok">Matched</span> : null}
              {Object.entries(a.reconciliation)
                .filter(([k, v]) => !['clean', 'items_done', 'items_failed', 'items_held'].includes(k) && (typeof v === 'number' || typeof v === 'string'))
                .map(([k, v]) => (
                  <span key={k} className="dim small num">
                    {RECON[k] ?? k} {k === 'amount_credited' ? formatAmount(Number(v)) : String(v)}
                  </span>
                ))}
            </>
          )}
          {a.failure && (
            <span className="tag attn">
              OCS refused {String(a.failure.operation ?? 'the request').replace(/_/g, ' ')}
              {a.failure.http_status !== undefined && ` · HTTP ${String(a.failure.http_status)}`}
            </span>
          )}
        </div>
      )}
      {/* 止まった実行は、やり直しを対象の一覧の前に置く(P4)。直る見込みが無ければ、やり直しは出さない */}
      {canRetry(a, me) && retryable > 0 && (
        <ActionBar
          id={a.adjustment_id}
          label="Retry"
          title={`Retry ${formatCount(retryable)} item${retryable > 1 ? 's' : ''}`}
          comment={{ label: 'Comment', min: 0 }}
          actions={[{ action: 'retry', text: `Retry ${formatCount(retryable)}`, primary: lead }]}
          onChanged={onChanged}
        />
      )}
      {stuckPermanent > 0 && (
        <div className="notice attn" role="note">
          <strong>{formatCount(stuckPermanent)} cannot be fixed by retrying</strong>
          <button type="button" className={`btn small-btn${lead && handsOffFailures(a, me) ? ' primary' : ''}`} disabled={exportFailed.busy} onClick={() => void exportFailed.run()}>
            {exportFailed.busy ? 'Exporting' : `Export ${formatCount(stuckPermanent)} failed`}
          </button>
          {!showItems && (
            <button type="button" className="btn quiet small-btn" onClick={() => setShowItems(true)}>
              Show
            </button>
          )}
          <span>Export the list for the records team. Retry returns once a record is fixed.</span>
        </div>
      )}
      {showItems && <Items a={a} />}
      <div className="cols">
        <div>
          <h3>Reason</h3>
          <p>{a.reason}</p>
          {a.evidence.length > 0 && (
            <ul className="evidence">
              {a.evidence.map((e, i) => (
                <li key={i}>
                  {/* 記録の ID そのものなら、ほかの画面と同じ等幅で */}
                  {e.ref_id === e.text ? <span className="mono">{e.text}</span> : e.text}
                  {e.ref_id && e.ref_id !== e.text && <span className="mono dim small"> {e.ref_id}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h3>Rollback plan</h3>
          <p>{a.rollback_plan || <span className="faint">—</span>}</p>
        </div>
        <div>
          <h3>Approvals</h3>
          <ul className="approvals">
            {a.required_approvals.map((r) => {
              const done = a.approvals.find((x) => x.decision === 'approved' && satisfies(r, [x.role]));
              return (
                <li key={r} className={done ? 'done' : 'todo'}>
                  <span className="unit">{roleLabel(r)}</span>
                  {done && ' '}
                  {done && (
                    <span className="dim small unit">
                      <span className="mono">{done.approver}</span> · {formatTime(done.decided_at)}
                      {done.comment && ` · ${done.comment}`}
                    </span>
                  )}
                </li>
              );
            })}
            {a.approvals
              .filter((x) => x.decision === 'rejected')
              .map((x) => (
                <li key={x.approver} className="rejected">
                  Rejected <span className="mono dim small">{x.approver}</span>
                  <span className="dim small"> {x.comment}</span>
                </li>
              ))}
          </ul>
        </div>
      </div>
      {a.status === 'proposed' && <Decide a={a} headId={headId} lead={lead} caution={!!source && !source.confirmed_cause && source.causes.length > 0} onChanged={onChanged} />}
      {a.reversal && <ReversalBlock a={a} lead={lead} onChanged={onChanged} />}
      {canReverse(a, me) && !reversing && (
        <p className="decide">
          {/* 取り消しは例外の操作。主の操作と並べて目を引かないよう、文字だけのボタンに */}
          <button type="button" className="btn quiet small-btn" onClick={() => setReversing(true)}>
            {a.kind === 'settlement_hold' ? 'Request release…' : a.kind === 'credit' ? 'Reverse the whole credit…' : 'Request reversal…'}
          </button>
        </p>
      )}
      {canReverse(a, me) && reversing && (
        <ActionBar
          id={a.adjustment_id}
          label={a.kind === 'settlement_hold' ? 'Release' : 'Reverse'}
          title={a.kind === 'settlement_hold' ? 'Release the held settlement' : 'Request a reversal'}
          comment={{ label: a.kind === 'settlement_hold' ? 'Why release (e.g. partner re-sent the file)' : 'Reason for reversal', min: 10 }}
          actions={[{ action: 'reverse', text: a.kind === 'settlement_hold' ? 'Request release' : 'Request reversal' }]}
          onChanged={onChanged}
        />
      )}
      </>
      )}
    </li>
  );
}

/** P2: 承認するか、却下するか。 */
// caution: 元の原因がまだ確定していない。承認を主の操作として促さず、理由を操作の横に出す
function Decide({ a, headId, lead, caution, onChanged }: { a: Adjustment; headId: string; lead: boolean; caution: boolean; onChanged: () => void }) {
  const { me } = useSession();
  const gate = approveGate(a, me);
  const others = a.missing_approvals.filter((r) => !satisfies(r, me.roles));
  // 押せない承認ボタンは出さない。理由だけを札で示す
  if (!gate.allowed)
    return gate.reason ? (
      <p className="decide" id={`${headId}-why`}>
        <span className="tag">{gate.reason}</span>
      </p>
    ) : null;
  return (
    <>
      {/* 提案の書式と同じ注意の帯: 原因が確定する前の承認は、推定の原因に基づく */}
      {caution && (
        <p className="notice warn" role="note">
          <strong>The cause is not confirmed</strong>
          <span>This adjustment is based on the likely cause. Approve only if the evidence is enough.</span>
        </p>
      )}
      <ActionBar
        id={a.adjustment_id}
        label="Decision"
        comment={{ label: 'Comment', min: 0 }}
        actions={[
          { action: 'approve', text: 'Approve', primary: lead && !caution },
          { action: 'reject', text: 'Reject', needsComment: true },
        ]}
        note={others.length > 0 ? `Also needs ${others.map(roleLabel).join(', ')}` : undefined}
        onChanged={onChanged}
      />
    </>
  );
}

/** P6: 取り消しを認めるか。依頼の中身と、そろえる承認。 */
function ReversalBlock({ a, lead, onChanged }: { a: Adjustment; lead: boolean; onChanged: () => void }) {
  const { me } = useSession();
  const r = a.reversal!;
  const gate = reversalGate(a, me);
  return (
    <div className="sub-block">
      <h3>
        {a.kind === 'settlement_hold' ? 'Release' : 'Reversal'} <span className="tag warn">{r.state === 'approved' ? 'Approved · running' : 'Requested'}</span>
      </h3>
      <p>
        <span className="mono">{r.requested_by}</span> · {r.reason}
      </p>
      <ul className="approvals">
        {r.required_approvals.map((req) => {
          const done = r.approvals.find((x) => satisfies(req, [x.role]));
          return (
            <li key={req} className={done ? 'done' : 'todo'}>
              {roleLabel(req)}
              {done && (
                <span className="dim small">
                  {' '}
                  <span className="mono">{done.approver}</span> · {formatTime(done.decided_at)}
                </span>
              )}
            </li>
          );
        })}
      </ul>
      {gate.allowed ? (
        <ActionBar
          id={a.adjustment_id}
          label="Reversal decision"
          comment={{ label: 'Comment', min: 0 }}
          actions={[
            { action: 'reverse/approve', text: 'Approve reversal', primary: lead },
            { action: 'reverse/reject', text: 'Reject reversal', needsComment: true },
          ]}
          onChanged={onChanged}
        />
      ) : (
        gate.reason && <p className="dim small">{gate.reason}</p>
      )}
    </div>
  );
}

/** コメント1つと、ボタンをいくつか並べた操作の帯。操作ごとにコメントを分ける。 */
function ActionBar({
  id,
  label,
  title,
  comment,
  actions,
  note,
  onChanged,
}: {
  id: string;
  label: string;
  title?: string;
  comment: { label: string; min: number };
  actions: { action: AdjustmentAction; text: string; primary?: boolean; needsComment?: boolean }[];
  note?: string;
  onChanged: () => void;
}) {
  const api = useApi();
  const [text, setText] = useState('');
  const act = useAction(async (action: AdjustmentAction) => {
    await api.decide(id, action, text.trim());
    setText('');
    onChanged();
  });
  const inputId = `${id}-${label.replace(/\s/g, '-')}`;
  const split = actions.some((x) => x.needsComment);
  const before = split ? actions.filter((x) => !x.needsComment) : [];
  const after = split ? actions.filter((x) => x.needsComment) : actions;
  const long = text.trim().length >= comment.min;
  return (
    <div className="decide-wrap">
      {title && <h3>{title}</h3>}
      <div className="decide">
        {/* 一言の要る操作(却下)だけが欄を使うときは、欄をその操作のすぐ横に、押すだけの操作を先に。全部が欄を使うときは欄が先 */}
        {before.map((x) => (
          <button
            key={x.action}
            type="button"
            className={`btn${x.primary ? ' primary' : ''}`}
            disabled={act.busy || !long || (x.needsComment && !text.trim())}
            title={x.needsComment && !text.trim() ? 'Add a comment' : undefined}
            onClick={() => void act.run(x.action)}
          >
            {x.text}
          </button>
        ))}
        <label htmlFor={inputId}>
          {/* 何を書けば押せるかを、欄の見出しに出す(押せないボタンの理由)。見出しは1行 */}
          <span>
            {comment.label}
            {comment.min > 0 ? <span className="req"> · {comment.min}+ characters</span> : actions.some((x) => x.needsComment) && <span className="req"> · needed to {actions.find((x) => x.needsComment)!.text.toLowerCase()}</span>}
          </span>
          <input id={inputId} value={text} minLength={comment.min || undefined} maxLength={500} onChange={(e) => setText(e.target.value)} />
        </label>
        {after.map((x) => (
          <button
            key={x.action}
            type="button"
            className={`btn${x.primary ? ' primary' : ''}`}
            disabled={act.busy || !long || (x.needsComment && !text.trim())}
            title={x.needsComment && !text.trim() ? 'Add a comment' : undefined}
            onClick={() => void act.run(x.action)}
          >
            {x.text}
          </button>
        ))}
      </div>
      {note && <p className="dim small decide-note">{note}</p>}
      <InlineError error={act.error} />
    </div>
  );
}

/** 対象の加入者の一覧(承認の前に確かめる)。全件をたどれ、CSV に書き出せる。 */
const ITEM_FILTERS = [
  ['all', 'All'],
  ['failed', 'Failed'],
  ['held', 'Held'],
] as const;

/** 対象の一覧。止まった実行(P4)では、失敗した対象から見せる。 */
function Items({ a }: { a: Adjustment }) {
  const api = useApi();
  const id = a.adjustment_id;
  const stuck = a.item_states.failed + a.item_states.held > 0;
  const [filter, setFilter] = useState<'all' | 'failed' | 'held'>(a.item_states.failed > 0 ? 'failed' : a.item_states.held > 0 ? 'held' : 'all');
  return (
    <div className="sub-block">
      {stuck && (
        <div className="segmented small" role="tablist" aria-label="Item state">
          {ITEM_FILTERS.map(([k, text]) => (
            <button key={k} type="button" role="tab" aria-selected={filter === k} className={filter === k ? 'on' : ''} onClick={() => setFilter(k)}>
              {text} <span className="num">{formatCount(k === 'all' ? a.subscriber_count : a.item_states[k])}</span>
            </button>
          ))}
        </div>
      )}
      <PagedList
        key={filter}
        exportable={!(filter === 'failed' && retryCounts(a).stuckPermanent > 0)}
        load={(after, limit, s) => api.adjustmentItems(id, after, limit, s, filter === 'all' ? undefined : filter)}
        columns={[{ label: 'Subscriber' }, { label: 'Amount', right: true }, { label: 'Batch', right: true }, { label: 'State' }, { label: 'Why' }]}
        row={(it: AdjustmentItem) => (
          <tr key={it.sub_token}>
            <th scope="row">
              <a className="mono" href={href('bill', it.sub_token)}>
                {it.sub_token}
              </a>
            </th>
            <td className="r num">{formatAmount(it.amount)}</td>
            <td className="r num">{it.batch_no}</td>
            <td>
              <span className={it.state === 'failed' ? 'tag attn' : it.state === 'held' ? 'tag warn' : it.state === 'done' ? 'tag ok' : 'tag'}>{ITEM_STATE[it.state]}</span>
            </td>
            <td className="small">
              {it.failure
                ? `${FAIL_REASON[it.failure.reason] ?? it.failure.reason}${it.failure.http_status ? ` · HTTP ${it.failure.http_status}` : ''}`
                : it.held_reason
                  ? (HELD_REASON[it.held_reason] ?? it.held_reason)
                  : ''}
            </td>
          </tr>
        )}
        csv={{
          header: ['sub_token', 'amount', 'batch_no', 'state', 'held_reason', 'failure_reason', 'http_status'],
          line: (it) => [it.sub_token, it.amount, it.batch_no, it.state, it.held_reason ?? '', it.failure?.reason ?? '', it.failure?.http_status ?? ''],
        }}
        filename={`adjustment-${id}-items.csv`}
      />
    </div>
  );
}
