// 承認。承認者が「根拠は十分か、承認するか」を決める画面。人の手を待っているものと、済んだものに分ける。
// 1件の中で下す判断(console/WORKFLOWS.md): P2 承認・却下、P3 実行の結果、P4 やり直し、P5 取り消しの依頼、P6 取り消しの承認・却下。
import { useMemo, useState } from 'react';
import type { Adjustment, AdjustmentItem } from '../api/types';
import type { AdjustmentAction } from '../api/endpoints';
import { href, useAction, useApi, useAsync, useSession } from '../lib/app';
import { formatAmount, formatCount, formatTime, kindLabel, statusLabel, statusTag } from '../lib/format';
import { approveGate, awaitsPeople, canRetry, canReverse, reversalGate, roleLabel, satisfies, statusTimeline } from '../lib/logic';
import { Async, InlineError, PageHead } from '../components/bits';

const RECON: Record<string, string> = {
  items_done: 'done',
  items_failed: 'failed',
  amount_credited: 'credited',
  mismatched: 'mismatched',
  actual_version: 'live version',
  previous_version: 'previous version',
};
const ITEM_STATE = { pending: 'Pending', done: 'Done', failed: 'Failed', reversed: 'Reversed' } as const;
/** 対象の加入者の一覧で、一度に読む件数。 */
const ITEMS_PAGE = 1000;

export function Approvals({ focus }: { focus: string | null }) {
  const api = useApi();
  const state = useAsync((s) => api.adjustments(s), [], 20_000);
  const all = useMemo(() => [...(state.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)), [state.data]);
  const focused = all.find((a) => a.adjustment_id === focus);
  const [tab, setTab] = useState<'pending' | 'done' | null>(null);
  const current = tab ?? (focused && !awaitsPeople(focused) ? 'done' : 'pending');
  const list = all.filter((a) => (current === 'pending' ? awaitsPeople(a) : !awaitsPeople(a)));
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
          <ul className="proposals">
            {list.map((a) => (
              <Proposal key={a.adjustment_id} a={a} focused={a.adjustment_id === focus} onChanged={state.reload} />
            ))}
          </ul>
        )}
      </Async>
    </>
  );
}

/** 何をするかを一文で。内部の値(amount_mode=fixed など)は出さない。 */
function target(a: Adjustment): string {
  const p = a.params as Record<string, unknown>;
  const str = (k: string) => (typeof p[k] === 'string' || typeof p[k] === 'number' ? String(p[k]) : '');
  if (a.kind === 'tariff_rollback') return `${str('tariff_id')} → ${str('to_version')}`;
  if (a.kind === 'settlement_hold') return `${str('partner_id')} · usage ${str('usage_date')}`;
  const each = p.amount_mode === 'fixed' && typeof p.amount === 'number' ? `${formatAmount(p.amount)} each` : 'refund each overcharge';
  return a.scope === 'single' && str('sub_token') ? `${str('sub_token')} · ${each}` : each;
}

function Proposal({ a, focused, onChanged }: { a: Adjustment; focused: boolean; onChanged: () => void }) {
  const { me } = useSession();
  const [showItems, setShowItems] = useState(false);
  const headId = `adj-${a.adjustment_id}`;
  const items = a.item_states;
  const hasItems = items.done > 0 || items.failed > 0 || items.pending > 0 || items.reversed > 0;

  return (
    <li className={`proposal${focused ? ' focused' : ''}`} aria-labelledby={headId}>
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
            <li key={s.key} className={s.state} aria-current={s.state === 'current' ? 'step' : undefined}>
              {statusLabel(s.key)}
            </li>
          ))}
        </ol>
      </div>
      <p className="target mono">{target(a)}</p>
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
        {(a.kind === 'credit' || a.total_amount > 0) && (
          <div>
            <dt>{a.kind === 'credit' ? 'Total credit' : 'Amount'}</dt>
            <dd className="num">{a.kind === 'credit' ? <span className="over">{formatAmount(a.total_amount)}</span> : formatAmount(a.total_amount)}</dd>
          </div>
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
            </dd>
          </div>
        )}
      </dl>
      {showItems && <Items id={a.adjustment_id} total={a.subscriber_count} />}
      <div className="cols">
        <div>
          <h3>Reason</h3>
          <p>{a.reason}</p>
          {a.evidence.length > 0 && (
            <ul className="evidence">
              {a.evidence.map((e, i) => (
                <li key={i}>
                  {e.text}
                  {e.ref_id && <span className="mono dim small"> {e.ref_id}</span>}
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
                  {roleLabel(r)}
                  {done && (
                    <span className="dim small">
                      {' '}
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
          {hasItems && (
            <p className="small num">
              <span className="ok">{formatCount(items.done)} done</span> · {formatCount(items.pending)} pending ·{' '}
              <span className={items.failed ? 'bad' : ''}>{formatCount(items.failed)} failed</span> · {formatCount(items.reversed)} reversed
            </p>
          )}
          {a.failure && (
            <p className="small mono bad">
              {Object.entries(a.failure)
                .map(([k, v]) => `${k} ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
                .join(' · ')}
            </p>
          )}
          {a.reconciliation && (
            <p className="small">
              {a.reconciliation.clean === false ? <span className="tag attn">Mismatch</span> : a.reconciliation.clean === true ? <span className="tag ok">Matched</span> : null}{' '}
              <span className="mono dim">
                {Object.entries(a.reconciliation)
                  .filter(([k, v]) => k !== 'clean' && (typeof v === 'number' || typeof v === 'string'))
                  .map(([k, v]) => `${RECON[k] ?? k} ${String(v)}`)
                  .join(' · ')}
              </span>
            </p>
          )}
        </div>
      </div>
      {a.status === 'proposed' && <Decide a={a} headId={headId} onChanged={onChanged} />}
      {canRetry(a, me) && (
        <ActionBar
          id={a.adjustment_id}
          label="Retry"
          title="Retry failed items"
          comment={{ label: 'Comment', min: 0 }}
          actions={[{ action: 'retry', text: 'Retry failed items', primary: true }]}
          onChanged={onChanged}
        />
      )}
      {a.reversal && <ReversalBlock a={a} onChanged={onChanged} />}
      {canReverse(a, me) && (
        <ActionBar
          id={a.adjustment_id}
          label="Reverse"
          title="Request a reversal"
          comment={{ label: 'Reason for reversal', min: 10 }}
          actions={[{ action: 'reverse', text: 'Request reversal' }]}
          onChanged={onChanged}
        />
      )}
    </li>
  );
}

/** P2: 承認するか、却下するか。 */
function Decide({ a, headId, onChanged }: { a: Adjustment; headId: string; onChanged: () => void }) {
  const { me } = useSession();
  const gate = approveGate(a, me);
  const others = a.missing_approvals.filter((r) => !satisfies(r, me.roles));
  if (!gate.allowed)
    return (
      <div className="decide">
        <button type="button" className="btn primary" disabled aria-describedby={`${headId}-why`}>
          Approve
        </button>
        <span id={`${headId}-why`} className="dim small">
          {gate.reason}
        </span>
      </div>
    );
  return (
    <ActionBar
      id={a.adjustment_id}
      label="Decision"
      comment={{ label: 'Comment', min: 0 }}
      actions={[
        { action: 'approve', text: 'Approve', primary: true },
        { action: 'reject', text: 'Reject', needsComment: true },
      ]}
      note={others.length > 0 ? `Also needs ${others.map(roleLabel).join(', ')}` : undefined}
      onChanged={onChanged}
    />
  );
}

/** P6: 取り消しを認めるか。依頼の中身と、そろえる承認。 */
function ReversalBlock({ a, onChanged }: { a: Adjustment; onChanged: () => void }) {
  const { me } = useSession();
  const r = a.reversal!;
  const gate = reversalGate(a, me);
  return (
    <div className="sub-block">
      <h3>
        Reversal <span className="tag warn">{r.state === 'approved' ? 'Approved · running' : 'Requested'}</span>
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
            { action: 'reverse/approve', text: 'Approve reversal', primary: true },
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
  const long = text.trim().length >= comment.min;
  return (
    <div className="decide-wrap">
      {title && <h3>{title}</h3>}
      <div className="decide">
        <label htmlFor={inputId}>
          {comment.label}
          <input id={inputId} value={text} minLength={comment.min || undefined} maxLength={500} onChange={(e) => setText(e.target.value)} />
        </label>
        {actions.map((x) => (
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
        {note && <span className="dim small">{note}</span>}
      </div>
      <InlineError error={act.error} />
    </div>
  );
}

/** 対象の加入者の一覧(承認の前に確かめる)。 */
function Items({ id, total }: { id: string; total: number }) {
  const api = useApi();
  const state = useAsync((s) => api.adjustment(id, ITEMS_PAGE, s), [id]);
  return (
    <div className="sub-block">
      <Async state={state} isEmpty={(d) => !d.items?.length} empty="No subscribers">
        {(d) => (
          <>
            {total > (d.items?.length ?? 0) && (
              <p className="small dim num">
                First {formatCount(d.items?.length)} of {formatCount(total)}
              </p>
            )}
            <div className="scroll-box">
              <table className="rows">
                <thead>
                  <tr>
                    <th scope="col">Subscriber</th>
                    <th scope="col" className="r">Amount</th>
                    <th scope="col" className="r">Batch</th>
                    <th scope="col">State</th>
                  </tr>
                </thead>
                <tbody>
                  {(d.items ?? []).map((it: AdjustmentItem) => (
                    <tr key={it.sub_token}>
                      <th scope="row">
                        <a className="mono" href={href('bill', it.sub_token)}>
                          {it.sub_token}
                        </a>
                      </th>
                      <td className="r num">{formatAmount(it.amount)}</td>
                      <td className="r num">{it.batch_no}</td>
                      <td>
                        <span className={it.state === 'failed' ? 'tag attn' : it.state === 'done' ? 'tag ok' : 'tag'}>{ITEM_STATE[it.state]}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Async>
    </div>
  );
}
