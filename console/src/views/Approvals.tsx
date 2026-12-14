// 承認待ち。提案の中身(種類・範囲・加入者数・合計・根拠・戻し方)と、残っている承認を見せる。
import { useMemo, useState } from 'react';
import type { Adjustment } from '../api/types';
import { href, useAction, useApi, useAsync, useSession } from '../lib/app';
import { formatAmount, formatCount, formatTime, kindLabel, statusLabel } from '../lib/format';
import { approveGate, canReverse, roleLabel, satisfies, statusTimeline } from '../lib/logic';
import { Async, InlineError, PageHead } from '../components/bits';

const RECON: Record<string, string> = {
  items_done: '済み',
  items_failed: '失敗',
  amount_credited: '補償した額',
  mismatched: '合わない件数',
  actual_version: 'いまの版',
  previous_version: '前の版',
};

export function Approvals({ focus }: { focus: string | null }) {
  const api = useApi();
  const state = useAsync((s) => api.adjustments(s), [], 20_000);
  const [showAll, setShowAll] = useState(false);
  const list = useMemo(() => {
    const all = [...(state.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
    return showAll ? all : all.filter((a) => a.status === 'proposed' || a.status === 'approved' || a.adjustment_id === focus);
  }, [state.data, showAll, focus]);

  return (
    <>
      <PageHead
        title="承認待ち"
        sub="残高や料金設定を変える操作は、承認されるまで実行されません。"
        right={
          <label className="check">
            <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} />
            終わったものも表示
          </label>
        }
      />
      <Async state={state} isEmpty={() => list.length === 0} empty="承認を待っている提案はありません。">
        {() => (
          <ul className="proposals">
            {list.map((a) => (
              <Proposal key={a.adjustment_id} a={a} onChanged={state.reload} />
            ))}
          </ul>
        )}
      </Async>
    </>
  );
}

function Proposal({ a, onChanged }: { a: Adjustment; onChanged: () => void }) {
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

  return (
    <li className="proposal" aria-labelledby={headId}>
      <div className="proposal-head">
        <h2 id={headId}>
          {kindLabel(a.kind)}
          <span className="tag">{a.scope === 'bulk' ? '一括' : '単発'}</span>
        </h2>
        <ol className="steps" aria-label="進み具合">
          {statusTimeline(a.status).map((s) => (
            <li key={s.key} className={s.state} aria-current={s.state === 'current' ? 'step' : undefined}>
              {statusLabel(s.key)}
            </li>
          ))}
        </ol>
      </div>
      <p>{a.reason}</p>
      <dl className="figures">
        {(a.kind === 'credit' || a.subscriber_count > 0) && (
          <div>
            <dt>加入者</dt>
            <dd className="num">{formatCount(a.subscriber_count)}</dd>
          </div>
        )}
        {(a.kind === 'credit' || a.total_amount > 0) && (
          <div>
            <dt>{a.kind === 'credit' ? '合計(加入者に返す金額)' : '対象の金額'}</dt>
            <dd className="num">{a.kind === 'credit' ? <span className="over">{formatAmount(a.total_amount)}</span> : formatAmount(a.total_amount)}</dd>
          </div>
        )}
        <div>
          <dt>提案者</dt>
          <dd className="mono">{a.requested_by}</dd>
        </div>
        <div>
          <dt>提案の時刻(UTC)</dt>
          <dd className="num">{formatTime(a.created_at)}</dd>
        </div>
        {a.incident_id && (
          <div>
            <dt>インシデント</dt>
            <dd>
              <a className="mono" href={href('incidents', a.incident_id)}>
                {a.incident_id}
              </a>
            </dd>
          </div>
        )}
      </dl>
      {Object.keys(a.params).length > 0 && (
        <p className="mono dim small">
          {Object.entries(a.params)
            .map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
            .join('  ')}
        </p>
      )}
      <div className="cols">
        <div>
          <h3>根拠</h3>
          {a.evidence.length ? (
            <ul className="evidence">
              {a.evidence.map((e, i) => (
                <li key={i}>
                  {e.text}
                  {e.ref_id && <span className="mono dim small"> {e.ref_id}</span>}
                </li>
              ))}
            </ul>
          ) : (
            <p className="dim">根拠が付いていません。</p>
          )}
        </div>
        <div>
          <h3>戻し方</h3>
          <p>{a.rollback_plan || <span className="dim">書かれていません。</span>}</p>
        </div>
        <div>
          <h3>承認</h3>
          <ul className="approvals">
            {a.required_approvals.map((r) => {
              const done = a.approvals.find((x) => x.decision === 'approved' && satisfies(r, [x.role]));
              return (
                <li key={r} className={done ? 'done' : 'todo'}>
                  {roleLabel(r)}
                  {done ? (
                    <span className="dim small">
                      {' '}
                      <span className="mono">{done.approver}</span> ・ {formatTime(done.decided_at)}
                      {done.comment && ` ・ ${done.comment}`}
                    </span>
                  ) : (
                    <span className="dim small"> {a.status === 'proposed' ? 'まだ' : '—'}</span>
                  )}
                </li>
              );
            })}
            {a.approvals
              .filter((x) => x.decision === 'rejected')
              .map((x) => (
                <li key={x.approver} className="todo">
                  却下 <span className="mono dim small">{x.approver}</span>
                  <span className="dim small"> {x.comment}</span>
                </li>
              ))}
          </ul>
          {(a.item_states.done > 0 || a.item_states.failed > 0 || a.item_states.pending > 0 || a.item_states.reversed > 0) && (
            <p className="dim small num">
              対象: 済み {formatCount(a.item_states.done)} ・ 待ち {formatCount(a.item_states.pending)} ・ 失敗 {formatCount(a.item_states.failed)} ・ 取り消し {formatCount(a.item_states.reversed)}
            </p>
          )}
          {a.reversal_requested && a.status !== 'reversed' && <p className="small">取り消しを依頼済みです。実行の結果を待っています。</p>}
          {a.reconciliation && (
            <p className="dim small">
              照合: {a.reconciliation.clean === false ? '差があります。' : a.reconciliation.clean === true ? '差はありません。' : ''}{' '}
              <span className="mono">
                {Object.entries(a.reconciliation)
                  .filter(([k, v]) => k !== 'clean' && (typeof v === 'number' || typeof v === 'string'))
                  .map(([k, v]) => `${RECON[k] ?? k} ${String(v)}`)
                  .join(' ・ ')}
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
                コメント
                <input value={comment} maxLength={500} onChange={(e) => setComment(e.target.value)} />
              </label>
              <button type="button" className="btn primary" disabled={act.busy} onClick={() => void act.run('approve')}>
                承認する
              </button>
              <button type="button" className="btn" disabled={act.busy || !comment.trim()} title={comment.trim() ? undefined : '却下にはコメントが要ります'} onClick={() => void act.run('reject')}>
                却下する
              </button>
              {others.length > 0 && <span className="dim small">実行には、ほかに {others.map(roleLabel).join('・')} の承認が要ります。</span>}
            </>
          ) : (
            <>
              <button type="button" className="btn primary" disabled aria-describedby={`${headId}-why`}>
                承認する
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
            取り消す理由(10 文字以上)
            <input value={comment} minLength={10} maxLength={500} onChange={(e) => setComment(e.target.value)} />
          </label>
          <button type="button" className="btn" disabled={act.busy || comment.trim().length < 10} onClick={() => void act.run('reverse')}>
            実行を取り消す
          </button>
          <span className="dim small">戻し方に沿って逆の操作を行い、監査記録に残します。</span>
        </div>
      )}
      <InlineError error={act.error} />
    </li>
  );
}
