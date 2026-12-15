// 承認。承認者が「根拠は十分か、承認するか」を決める画面。待っているものと、済んだものに分ける。
import { useMemo, useState } from 'react';
import type { Adjustment } from '../api/types';
import { href, useAction, useApi, useAsync, useSession } from '../lib/app';
import { formatAmount, formatCount, formatTime, kindLabel, statusLabel } from '../lib/format';
import { approveGate, canReverse, roleLabel, satisfies, statusTimeline } from '../lib/logic';
import { Async, InlineError, PageHead } from '../components/bits';

const RECON: Record<string, string> = {
  items_done: 'done',
  items_failed: 'failed',
  amount_credited: 'credited',
  mismatched: 'mismatched',
  actual_version: 'live version',
  previous_version: 'previous version',
};

const pending = (a: Adjustment) => a.status === 'proposed' || a.status === 'approved';

export function Approvals({ focus }: { focus: string | null }) {
  const api = useApi();
  const state = useAsync((s) => api.adjustments(s), [], 20_000);
  const all = useMemo(() => [...(state.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)), [state.data]);
  const focused = all.find((a) => a.adjustment_id === focus);
  const [tab, setTab] = useState<'pending' | 'done' | null>(null);
  const current = tab ?? (focused && !pending(focused) ? 'done' : 'pending');
  const list = all.filter((a) => (current === 'pending' ? pending(a) : !pending(a)));
  const counts = { pending: all.filter(pending).length, done: all.filter((a) => !pending(a)).length };

  return (
    <>
      <PageHead
        title="Approvals"
        right={
          <div className="segmented" role="tablist" aria-label="Status">
            {(['pending', 'done'] as const).map((k) => (
              <button key={k} type="button" role="tab" aria-selected={current === k} className={current === k ? 'on' : ''} onClick={() => setTab(k)}>
                {k === 'pending' ? 'Pending' : 'Done'} <span className="num">{formatCount(counts[k])}</span>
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
  const api = useApi();
  const { me } = useSession();
  const [comment, setComment] = useState('');
  const gate = approveGate(a, me);
  const others = a.missing_approvals.filter((r) => !satisfies(r, me.roles));
  const act = useAction(async (action: 'approve' | 'reject' | 'reverse') => {
    await api.decide(a.adjustment_id, action, comment.trim());
    setComment('');
    onChanged();
  });
  const reversible = canReverse(a, me) && a.requested_by !== me.user_id;
  const headId = `adj-${a.adjustment_id}`;
  const items = a.item_states;
  const hasItems = items.done > 0 || items.failed > 0 || items.pending > 0 || items.reversed > 0;

  return (
    <li className={`proposal${focused ? ' focused' : ''}`} aria-labelledby={headId}>
      <div className="proposal-head">
        <h2 id={headId}>
          {kindLabel(a.kind)}
          <span className="tag">{a.scope === 'bulk' ? 'Bulk' : 'Single'}</span>
        </h2>
        <ol className="steps" aria-label="Progress">
          {statusTimeline(a.status).map((s) => (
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
            <dd className="num">{formatCount(a.subscriber_count)}</dd>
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
          {a.reversal_requested && a.status !== 'reversed' && <p className="small"><span className="tag warn">Reversal requested</span></p>}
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
      {a.status === 'proposed' && (
        <div className="decide">
          {gate.allowed ? (
            <>
              <label>
                Comment
                <input value={comment} maxLength={500} onChange={(e) => setComment(e.target.value)} />
              </label>
              <button type="button" className="btn primary" disabled={act.busy} onClick={() => void act.run('approve')}>
                Approve
              </button>
              <button type="button" className="btn" disabled={act.busy || !comment.trim()} title={comment.trim() ? undefined : 'Add a comment to reject'} onClick={() => void act.run('reject')}>
                Reject
              </button>
              {others.length > 0 && <span className="dim small">Also needs {others.map(roleLabel).join(', ')}</span>}
            </>
          ) : (
            <>
              <button type="button" className="btn primary" disabled aria-describedby={`${headId}-why`}>
                Approve
              </button>
              <span id={`${headId}-why`} className="dim small">
                {gate.reason}
              </span>
            </>
          )}
        </div>
      )}
      {reversible && (
        <div className="decide">
          <label>
            Reason for reversal
            <input value={comment} minLength={10} maxLength={500} onChange={(e) => setComment(e.target.value)} />
          </label>
          <button type="button" className="btn" disabled={act.busy || comment.trim().length < 10} onClick={() => void act.run('reverse')}>
            Reverse
          </button>
        </div>
      )}
      <InlineError error={act.error} />
    </li>
  );
}
