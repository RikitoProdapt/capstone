// インシデントの詳細。分析担当が「原因はこれか・影響はいくらか・何をするか」を決める画面。
// 並び: 見出し(主な操作) → 要約(最有力の原因と影響額) → 原因の順位と根拠 → 影響の内訳 → 是正 → 根拠の表(畳む)。
import { useRef, useState, type FormEvent } from 'react';
import type { ComplaintCounts, Adjustment, AdjustmentKind, Alarm, Evidence, ImpactView, Incident, IncidentDetail } from '../api/types';
import { href, navigate, useAction, useApi, useAsync, useSession } from '../lib/app';
import { adjustmentState, incidentEnd, incidentPhase, openFor, causeLabel, columnLabel, controlLabel, formatAmount, formatCount, formatScore, formatTime, kindLabel, since, statusLabel } from '../lib/format';
import { canUnmask, hasRole, myLimit, requiredApprovals, roleLabel } from '../lib/logic';
import { Unmask } from './Bill';
import { Amount, Async, CauseMark, Empty, Est, InlineError, PageHead, SigChips, Target } from '../components/bits';
import { CopilotPanel } from '../components/CopilotPanel';
import { PagedList } from '../components/PagedList';

export function IncidentDetailView({ id }: { id: string }) {
  const api = useApi();
  const state = useAsync((s) => api.incident(id, s), [id], 20_000);

  return (
    <>
      <p className="crumb">
        <a href={href('incidents')}>Incidents</a>
        <span aria-hidden="true"> / </span>
        <span className="mono">{id}</span>
      </p>
      <Async state={state}>{(inc) => <Body inc={inc} reload={state.reload} />}</Async>
    </>
  );
}

function Body({ inc, reload }: { inc: IncidentDetail; reload: () => void }) {
  const api = useApi();
  const { me } = useSession();
  const canAct = hasRole(me, 'ra_analyst', 'fraud_investigator');
  const [proposing, setProposing] = useState(false);
  const [closing, setClosing] = useState(false);
  const [merging, setMerging] = useState(false);
  const [splitting, setSplitting] = useState(false);
  const actionsRef = useRef<HTMLElement>(null);
  const done = inc.status === 'closed' || inc.status === 'merged';
  // 是正が済んだら、次の一手は「閉じる」。それまでは「是正を提案」。
  const closeFirst = inc.status === 'mitigated';
  // 見出しの数字はインシデントに保存された値。専用の API からは加入者の上位も取る。
  const impact = useAsync((s) => api.impact(inc.incident_id, s), [inc.incident_id, inc.updated_at]);
  const stored = impact.data?.stored;
  const im = stored && (stored.subscribers || stored.amount_over || stored.amount_under) ? stored : inc.impact;

  // 原因が決まる前は、1位の原因の Confirm が次の一手。是正が出ている間は、新しい提案を主にしない
  // 書式を開いている間は、その送信だけが主の操作
  const [withdrawing, setWithdrawing] = useState(false);
  const formOpen = proposing || closing || withdrawing || merging || splitting;
  // まとめられるのは、対応中で、終わっていない是正が無いもの(D9)
  const mergeable = (inc.status === 'open' || inc.status === 'confirmed') && !inc.adjustments.some((a) => ['proposed', 'approved', 'executed'].includes(a.status));
  const canMergeLater = inc.status === 'open' || inc.status === 'confirmed';
  const canSplit = canMergeLater && inc.alarms.filter((a) => a.status === 'open').length > 1;
  const fulls = useAsync((s) => (inc.adjustments.length ? api.adjustments(s, inc.incident_id) : Promise.resolve([])), [inc.incident_id, inc.updated_at]);
  // 止まった是正(要確認・失敗)があれば、それがこの件でいちばん重い状態。見出しに出し、承認の画面への移動を主にする
  const stuck = (fulls.data ?? []).find((a) => a.needs_attention || a.status === 'failed');
  const causeFirst = !stuck && !formOpen && !closeFirst && !inc.confirmed_cause && inc.causes.length > 0;
  const proposedAlready = inc.adjustments.some((a) => a.status === 'proposed' || a.status === 'approved');
  // 閉じるのを止める、終わっていない是正(閉じる書式と同じ判定)
  const openAdj = inc.adjustments.filter((a) => a.status === 'proposed' || a.status === 'approved' || a.status === 'executed').length;

  function openPropose() {
    setProposing(true);
    requestAnimationFrame(() => actionsRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  return (
    <div className="split">
      <div className="split-main">
        <PageHead
          title={inc.title}
          sub={
            <>
              <div className="head-line">
                {/* 段階は一覧のタブと同じ言葉。原因の確定は承認のカードと同じ札で、別に出す */}
                <span className={incidentPhase(inc.status).tag}>{incidentPhase(inc.status).label}</span>
                {!done && inc.confirmed_cause && <span className="tag ok">Cause confirmed · {causeLabel(inc.confirmed_cause)}</span>}
                {!done && !inc.confirmed_cause && inc.causes.length > 0 && <span className="tag warn">Cause not confirmed</span>}
              {stuck && (
                <>
                  <span className="tag attn">{stuck.needs_attention ? 'Needs attention' : 'Failed'}</span>
                  <a className="small" href={`#/approvals?id=${encodeURIComponent(stuck.adjustment_id)}`}>
                    {formatCount(stuck.item_states.failed)} failed items
                  </a>
                </>
              )}
              {inc.merged_into && (
                <a className="mono" href={href('incidents', inc.merged_into)}>
                  → {inc.merged_into}
                </a>
              )}
              <span className="meta num">
                {formatCount(inc.alarm_count)} alarms ·{' '}
                {incidentEnd(inc) ? `${inc.status === 'merged' ? 'merged' : 'closed'} ${formatTime(incidentEnd(inc)!)} · open ${openFor(inc.first_alarm_at, incidentEnd(inc))}` : `started ${since(inc.first_alarm_at)} ago`}
              </span>
              </div>
              <div className="head-line">
                <SigChips pairs={inc.signature} />
                {inc.assigned_to && <span className="dim small">Owner <span className="mono">{inc.assigned_to}</span></span>}
              </div>
            </>
          }
          right={
            canAct &&
            !done && (
              <div className="head-actions">
                {stuck && !formOpen && (
                  <a className="btn primary" href={`#/approvals?id=${encodeURIComponent(stuck.adjustment_id)}`}>
                    Review stuck credit
                  </a>
                )}

                {/* 是正が済んで閉じるのが次の一手のときだけ、閉じるを外に出す */}
                {closeFirst && !formOpen && openAdj === 0 && (
                  <button type="button" className="btn primary" onClick={() => setClosing(true)}>
                    Close incident
                  </button>
                )}
                <button type="button" className={`btn${closeFirst || causeFirst || proposedAlready || formOpen || stuck ? '' : ' primary'}`} onClick={openPropose}>
                  Propose adjustment
                </button>
                {/* 主の流れ(調べる → 確定 → 提案)で使わない操作は、ここにまとめる(担当、まとめ・分け、閉じる、装置のマスクを外す) */}
                <details className="more-menu">
                  <summary className="btn quiet">More</summary>
                  <div className="more-pop">
                    <Owner inc={inc} canAssign={canAct && !done} onChanged={reload} />
                    <div className="more-row">
                      {canMergeLater && (
                        <>
                          <button type="button" className="btn outlined" disabled={!mergeable} aria-describedby={mergeable ? undefined : 'open-adj'} onClick={() => setMerging(true)}>
                            Merge
                          </button>
                          {canSplit && (
                            <button type="button" className="btn outlined" disabled={!mergeable} aria-describedby={mergeable ? undefined : 'open-adj'} onClick={() => setSplitting(true)}>
                              Split
                            </button>
                          )}
                        </>
                      )}
                      {!(closeFirst && openAdj === 0) && (
                        <button type="button" className="btn outlined" disabled={openAdj > 0} aria-describedby={openAdj > 0 ? 'open-adj' : undefined} onClick={() => setClosing(true)}>
                          Close incident
                        </button>
                      )}
                    </div>
                    {openAdj > 0 && (
                      <span className="why-not" id="open-adj">
                        <a href="#h-actions" onClick={(e) => (e.preventDefault(), actionsRef.current?.scrollIntoView({ behavior: 'smooth' }))}>
                          {formatCount(openAdj)} adjustment{openAdj > 1 ? 's' : ''} open
                        </a>{' '}
                        · {stuck ? 'fix or reverse the stuck credit' : 'finish them'} to {canMergeLater ? (canSplit ? 'merge, split or close' : 'merge or close') : 'close'}
                      </span>
                    )}
                    {canUnmask(me) &&
                      inc.signature
                        .filter((p) => p.column === 'ne_token')
                        .map((p) => <Unmask key={p.value} token={p.value} label="Unmask element" />)}
                  </div>
                </details>
              </div>
            )
          }
        />
        {inc.closure && <Closure inc={inc} />}
        {closing && !done && <CloseForm inc={inc} onDone={reload} onCancel={() => setClosing(false)} />}
        {merging && mergeable && <MergeForm inc={inc} onCancel={() => setMerging(false)} />}
        {splitting && mergeable && <SplitForm inc={inc} onCancel={() => setSplitting(false)} />}
        <Summary inc={inc} im={im} credited={(fulls.data ?? []).filter((a) => a.kind === 'credit' && a.scope === 'bulk').reduce((n, a) => Math.max(n, a.item_states.done), 0)} />
        <Causes inc={inc} fulls={fulls.data ?? []} onChanged={reload} canConfirm={canAct && !done} leadConfirm={causeFirst} withdrawing={withdrawing} setWithdrawing={setWithdrawing} />
        <Breakdown inc={inc} im={im} view={impact.data} />
        <Actions inc={inc} fulls={fulls.data ?? []} canPropose={canAct} open={proposing} setOpen={setProposing} sectionRef={actionsRef} />
        {inc.restricted_notes !== undefined && <FraudNotes inc={inc} canWrite={hasRole(me, 'fraud_investigator') && !done} onChanged={reload} />}
        <Alarms incidentId={inc.incident_id} alarms={inc.alarms} total={inc.alarm_count} />
        <TariffChanges inc={inc} />
      </div>
      <aside className="split-side" aria-label="Copilot for this incident">
        <h2>Copilot</h2>
        <CopilotPanel incidentId={inc.incident_id} suggestions={suggestionsFor(inc)} />
      </aside>
    </div>
  );
}

/** D2: 不正か、正当な利用か。判断をメモに追記して残す(不正調査だけが読み書きする)。 */
function FraudNotes({ inc, canWrite, onChanged }: { inc: IncidentDetail; canWrite: boolean; onChanged: () => void }) {
  const api = useApi();
  const [text, setText] = useState('');
  const add = useAction(async () => {
    await api.addFraudNote(inc.incident_id, text.trim());
    setText('');
    onChanged();
  });
  return (
    <section className="block" aria-labelledby="h-notes">
      <h2 id="h-notes">
        Fraud notes <span className="tag">Restricted</span>
      </h2>
      <p className="answer">{inc.restricted_notes || <span className="dim">None</span>}</p>
      {canWrite && (
        <form
          className="form wide"
          onSubmit={(e) => {
            e.preventDefault();
            void add.run();
          }}
        >
          <label>
            <span>
              Add a note
              <span className="req"> · 10+ characters</span>
            </span>
            <textarea required rows={2} minLength={10} maxLength={4000} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <InlineError error={add.error} />
          <div className="actions">
            <button type="submit" className="btn" disabled={add.busy || text.trim().length < 10}>
              Add note
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

/** D5: 誰が持つか。担当にできる人を、いま持っている件数と一緒に出す。 */
function Owner({ inc, canAssign, onChanged }: { inc: IncidentDetail; canAssign: boolean; onChanged: () => void }) {
  const api = useApi();
  const people = useAsync((s) => (canAssign ? api.assignees(s) : Promise.resolve([])), [canAssign]);
  const assign = useAction(async (userId: string | null) => {
    await api.assign(inc.incident_id, userId);
    onChanged();
  });
  if (!canAssign) return inc.assigned_to ? <span className="meta">Owner <span className="mono">{inc.assigned_to}</span></span> : null;
  return (
    <span className="owner">
      <label htmlFor="owner" className="meta">
        Owner
      </label>
      <select id="owner" value={inc.assigned_to ?? ''} disabled={assign.busy} onChange={(e) => void assign.run(e.target.value || null)}>
        <option value="">Unassigned</option>
        {(people.data ?? []).map((p) => (
          <option key={p.user_id} value={p.user_id}>
            {p.display_name} · {p.open_incidents} open
          </option>
        ))}
        {inc.assigned_to && !(people.data ?? []).some((p) => p.user_id === inc.assigned_to) && <option value={inc.assigned_to}>{inc.assigned_to}</option>}
      </select>
      <InlineError error={assign.error} />
    </span>
  );
}

/** 閉じた記録。 */
function Closure({ inc }: { inc: IncidentDetail }) {
  const c = inc.closure!;
  return (
    <section className="block" aria-label="Closure">
      <p>
        <span className={c.resolution === 'remediated' ? 'tag ok' : 'tag'}>{c.resolution === 'remediated' ? 'Closed · remediated' : 'Closed · no action'}</span>{' '}
        {/* 原因を確定しないまま閉じたことも、閉じた記録に残す */}
        {!inc.confirmed_cause && inc.causes.length > 0 && <span className="tag warn">Cause not confirmed</span>}{' '}
        <span className="mono">{c.closed_by}</span> <span className="dim num">· {formatTime(c.closed_at)}</span>
      </p>
      <p>{c.note}</p>
    </section>
  );
}

/** D9: 別々に検知されたが同じ件か。まとめ先と理由を決めて、まとめる。 */
function MergeForm({ inc, onCancel }: { inc: IncidentDetail; onCancel: () => void }) {
  const api = useApi();
  const others = useAsync((s) => api.incidentPage({ status: ['open', 'confirmed'] }, s), []);
  const [into, setInto] = useState('');
  const [reason, setReason] = useState('');
  const merge = useAction(async () => {
    await api.mergeIncident(inc.incident_id, into, reason.trim());
    navigate(href('incidents', into));
  });
  const shared = (o: Incident) => o.signature.filter((p) => inc.signature.some((q) => q.column === p.column && q.value === p.value)).length;
  const candidates = (others.data?.items ?? []).filter((o) => o.incident_id !== inc.incident_id).sort((a, b) => shared(b) - shared(a));
  return (
    <section className="block next" aria-labelledby="h-merge">
      <h2 id="h-merge">Merge into another incident</h2>
      <form
        className="form wide"
        onSubmit={(e) => {
          e.preventDefault();
          void merge.run();
        }}
      >
        <label>
          Merge into
          <select required value={into} onChange={(e) => setInto(e.target.value)}>
            <option value="">Choose</option>
            {candidates.map((o) => (
              <option key={o.incident_id} value={o.incident_id}>
                {o.incident_id} · {o.title}
                {shared(o) > 0 ? ` · ${shared(o)} shared` : ''}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>
            Reason
            <span className="req"> · 10+ characters</span>
          </span>
          <textarea required rows={2} minLength={10} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <InlineError error={merge.error ?? others.error} />
        <div className="actions">
          <button type="submit" className="btn primary" disabled={merge.busy || !into || reason.trim().length < 10}>
            Merge
          </button>
          <button type="button" className="btn quiet" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

/** D9: 1つにまとめられたが別の問題か。検査と場所の値で、分けるアラームを決める。 */
function SplitForm({ inc, onCancel }: { inc: IncidentDetail; onCancel: () => void }) {
  const api = useApi();
  const open = inc.alarms.filter((a) => a.status === 'open');
  const controls = [...new Set(open.map((a) => a.control))];
  // 値が分かれている場所の列だけを、分ける条件の候補にする
  const columns = [...new Set(open.flatMap((a) => Object.keys(a.dims)))].filter((c) => new Set(open.map((a) => a.dims[c] ?? '')).size > 1);
  const [control, setControl] = useState('');
  const [dims, setDims] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const matches = open.filter((a) => (!control || a.control === control) && Object.entries(dims).every(([k, v]) => !v || a.dims[k] === v)).length;
  const chosen = Object.fromEntries(Object.entries(dims).filter(([, v]) => v));
  const usable = (control || Object.keys(chosen).length > 0) && matches > 0 && matches < open.length;
  const split = useAction(async () => {
    const into = await api.splitIncident(inc.incident_id, { ...(control ? { control } : {}), ...(Object.keys(chosen).length ? { dims: chosen } : {}) }, reason.trim());
    navigate(href('incidents', into));
  });
  return (
    <section className="block next" aria-labelledby="h-split">
      <h2 id="h-split">Split alarms into a new incident</h2>
      <form
        className="form wide"
        onSubmit={(e) => {
          e.preventDefault();
          void split.run();
        }}
      >
        {controls.length > 1 && (
          <label>
            Check
            <select value={control} onChange={(e) => setControl(e.target.value)}>
              <option value="">Any</option>
              {controls.map((c) => (
                <option key={c} value={c}>
                  {controlLabel(c)}
                </option>
              ))}
            </select>
          </label>
        )}
        {columns.map((c) => (
          <label key={c}>
            {columnLabel(c)}
            <select value={dims[c] ?? ''} onChange={(e) => setDims({ ...dims, [c]: e.target.value })}>
              <option value="">Any</option>
              {[...new Set(open.map((a) => a.dims[c]).filter((v): v is string => !!v))].map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
          </label>
        ))}
        <p className="num">
          <span className={`tag${usable ? ' active' : ''}`}>
            {formatCount(matches)} of {formatCount(open.length)} alarms
          </span>
        </p>
        <label>
          <span>
            Reason
            <span className="req"> · 10+ characters</span>
          </span>
          <textarea required rows={2} minLength={10} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <InlineError error={split.error} />
        <div className="actions">
          <button type="submit" className="btn primary" disabled={split.busy || !usable || reason.trim().length < 10}>
            Split
          </button>
          <button type="button" className="btn quiet" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

/** D4: この件は終わったか。理由(10 字以上)を残して閉じる。 */
function CloseForm({ inc, onDone, onCancel }: { inc: IncidentDetail; onDone: () => void; onCancel: () => void }) {
  const api = useApi();
  const [note, setNote] = useState('');
  const close = useAction(async () => {
    await api.closeIncident(inc.incident_id, note.trim());
    onDone();
  });
  const open = inc.adjustments.filter((a) => a.status === 'proposed' || a.status === 'approved' || a.status === 'executed');
  return (
    <section className="block next" aria-labelledby="h-close">
      <h2 id="h-close">Close incident</h2>
      {!inc.confirmed_cause && inc.causes.length > 0 && open.length === 0 && (
        <p className="notice warn" role="note">
          <strong>The cause is not confirmed</strong>
          <span>Closing records it as likely {causeLabel(inc.causes[0]!.cause)}.</span>
        </p>
      )}
      {open.length === 0 && inc.impact.amount_under > 0 && !inc.adjustments.some((a) => a.status === 'reconciled') && (
        <p className="notice warn" role="note">
          <strong>{formatAmount(inc.impact.amount_under)} leakage has no adjustment</strong>
          <span>If billing was not corrected another way, propose an adjustment first.</span>
        </p>
      )}
      {open.length > 0 && (
        <div className="notice warn" role="note">
          <strong>
            Finish or reject {open.length} open adjustment{open.length > 1 ? 's' : ''} first
          </strong>
          {open.map((a) => (
            <a key={a.adjustment_id} href={`#/approvals?id=${encodeURIComponent(a.adjustment_id)}`}>
              {kindLabel(a.kind)} · {statusLabel(a.status)}
            </a>
          ))}
        </div>
      )}
      <form
        className="form wide"
        onSubmit={(e) => {
          e.preventDefault();
          void close.run();
        }}
      >
        <label>
          <span>
            Note
            <span className="req"> · 10+ characters</span>
          </span>
          <textarea required rows={2} minLength={10} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Credits reconciled, no new alarms for 24 hours" />
        </label>
        <InlineError error={close.error} />
        <div className="actions">
          <button type="submit" className="btn primary" disabled={close.busy || note.trim().length < 10 || open.length > 0}>
            Close incident
          </button>
          <button type="button" className="btn quiet" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

/** 要約。判断に要る4つの数字だけ。 */
function Summary({ inc, im, credited }: { inc: IncidentDetail; im: IncidentDetail['impact']; credited: number }) {
  const top = inc.causes[0];
  const cause = inc.confirmed_cause ?? top?.cause;
  return (
    <section className={`block${inc.status === 'closed' || inc.status === 'merged' ? '' : ' lead'}`} aria-label="Summary">
      <dl className="figures summary">
        <div>
          <dt>{inc.confirmed_cause ? 'Cause' : 'Likely cause'}</dt>
          <dd>
            {cause ? (
              <>
                <CauseMark cause={cause} />
              </>
            ) : (
              <span className="faint">—</span>
            )}
          </dd>
        </div>
        <div>
          <dt>Subscribers{im.estimated && <Est />}</dt>
          <dd className="num">{formatCount(im.subscribers)}</dd>
        </div>
        <div>
          <dt>Overcharge</dt>
          <dd>
            <Amount value={im.amount_over} side="over" />
            {credited > 0 && im.amount_over > 0 && <span className="figure-note">credited to {formatCount(credited)} of {formatCount(im.subscribers)} subscribers</span>}
          </dd>
        </div>
        <div>
          <dt>Leakage</dt>
          <dd>
            <Amount value={im.amount_under} side="under" />
            {/* 閉じた件の取り漏れ: 是正で閉じたか、是正なしで閉じたか(再送などで直ったかは、閉じた記録の文で読む) */}
            {inc.closure && im.amount_under > 0 && (
              <span className="figure-note">
                {inc.closure.resolution === 'remediated' ? <span className="tag ok">Adjusted</span> : <span className="tag warn">Closed without adjustment</span>}
              </span>
            )}
          </dd>
        </div>
      </dl>
    </section>
  );
}

const complaintTotal = (c: ComplaintCounts) => c.related + c.pending + c.unrelated + c.needs_review;

/** 原因の確定で結び付けた苦情(ADR 0012)。合うと判定した苦情には、CRM に同じ状態を送っている。判定待ちは数十秒で決まる(画面は 20 秒ごとに読み直す)。 */
function LinkedComplaints({ c }: { c: ComplaintCounts }) {
  const { cause_confirmed, credited, withdrawn } = c.by_status;
  return (
    <div className="complaint-links" aria-label="Linked complaints">
      <span className="dim small">Linked complaints</span>
      {complaintTotal(c) === 0 ? (
        <span className="dim small">none</span>
      ) : (
        <>
          {cause_confirmed > 0 && <span className="tag active">Cause confirmed {formatCount(cause_confirmed)}</span>}
          {credited > 0 && <span className="tag ok">Credited {formatCount(credited)}</span>}
          {withdrawn > 0 && <span className="tag warn">Cause withdrawn {formatCount(withdrawn)}</span>}
          {c.pending > 0 && <span className="tag">Being checked {formatCount(c.pending)}</span>}
          {c.needs_review > 0 && <span className="tag warn">Needs review {formatCount(c.needs_review)}</span>}
          {c.unrelated > 0 && <span className="dim small">{formatCount(c.unrelated)} on other topics, not linked</span>}
        </>
      )}
    </div>
  );
}

function Causes({
  inc,
  fulls,
  onChanged,
  canConfirm,
  leadConfirm,
  withdrawing,
  setWithdrawing,
}: {
  inc: IncidentDetail;
  fulls: Adjustment[];
  onChanged: () => void;
  canConfirm: boolean;
  leadConfirm: boolean;
  withdrawing: boolean;
  setWithdrawing: (v: boolean) => void;
}) {
  const api = useApi();
  const confirm = useAction(async (cause: string) => {
    await api.confirmCause(inc.incident_id, cause);
    onChanged();
  });
  const [why, setWhy] = useState('');
  const [understood, setUnderstood] = useState(false);
  // この原因で出た是正(却下・取り消し済みは除く)。確定を取り消しても、これらは残る
  const live = inc.adjustments.filter((a) => !['rejected', 'reversed'].includes(a.status));
  const withdraw = useAction(async () => {
    await api.withdrawCause(inc.incident_id, why.trim());
    setWithdrawing(false);
    setWhy('');
    onChanged();
  });
  const max = inc.causes.reduce((m, c) => Math.max(m, c.score), 0) || 1;

  return (
    <section className="block" aria-labelledby="h-causes">
      <h2 id="h-causes">Causes</h2>
      {inc.causes.length === 0 ? (
        <Empty>Not ranked yet</Empty>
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
                  {confirmed && <span className="tag ok">Confirmed · {inc.confirmed_by ?? '—'}</span>}
                  {canConfirm && !confirmed && (
                    <button type="button" className={`btn ${leadConfirm && i === 0 ? 'primary' : 'quiet'}`} disabled={confirm.busy} onClick={() => void confirm.run(c.cause)}>
                      {inc.confirmed_cause ? 'Confirm instead' : 'Confirm'}
                    </button>
                  )}
                  {canConfirm && confirmed && !withdrawing && (
                    <button type="button" className="btn quiet" onClick={() => setWithdrawing(true)}>
                      Withdraw
                    </button>
                  )}
                </div>
                {c.evidence.length > 0 && (
                  <ul className="evidence">
                    {c.evidence.map((e, j) => (
                      <li key={j}>
                        {e.text}
                        <EvidenceMeta e={e} />
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {/* 確定の操作のそばに、確定で結び付いた苦情 */}
      {(inc.confirmed_cause || complaintTotal(inc.complaints) > 0) && <LinkedComplaints c={inc.complaints} />}
      {withdrawing && (
        <form
          className="form wide sub-block"
          onSubmit={(e) => {
            e.preventDefault();
            void withdraw.run();
          }}
        >
          {live.length > 0 && (
            <div className="notice warn" role="note">
              <strong>
                {live.length} adjustment{live.length > 1 ? 's' : ''} based on this cause stay as they are
              </strong>
              <span className="notice-links">
                {live.map((a) => {
                  // 承認の画面と同じ、いちばん手のかかる状態
                  const st = adjustmentState(fulls.find((x) => x.adjustment_id === a.adjustment_id) ?? a);
                  return (
                    <a key={a.adjustment_id} href={`#/approvals?id=${encodeURIComponent(a.adjustment_id)}`}>
                      {kindLabel(a.kind)} · {st.label}
                    </a>
                  );
                })}
              </span>
              {inc.complaints.related > 0 && (
                <span>
                  {formatCount(inc.complaints.related)} linked complaint{inc.complaints.related > 1 ? 's are' : ' is'} sent “cause withdrawn” in the CRM.
                </span>
              )}
              <label className="check">
                <input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} />
                Withdraw anyway
              </label>
            </div>
          )}
          <label>
            <span>
              Why withdraw
              <span className="req"> · 10+ characters</span>
            </span>
            <textarea required rows={2} minLength={10} maxLength={500} value={why} onChange={(e) => setWhy(e.target.value)} autoFocus />
          </label>
          <div className="actions">
            {(why.trim().length < 10 || (live.length > 0 && !understood)) && (
              <span className="why-not" id="withdraw-why">
                To withdraw,{' '}
                {[why.trim().length < 10 && 'give a reason of 10+ characters', live.length > 0 && !understood && 'tick Withdraw anyway']
                  .filter(Boolean)
                  .join(' and ')}
              </span>
            )}
            <button
              type="submit"
              className="btn primary"
              disabled={withdraw.busy || why.trim().length < 10 || (live.length > 0 && !understood)}
              aria-describedby={why.trim().length < 10 || (live.length > 0 && !understood) ? 'withdraw-why' : undefined}
            >
              Withdraw confirmation
            </button>
            <button type="button" className="btn quiet" onClick={() => setWithdrawing(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
      <InlineError error={confirm.error ?? withdraw.error} />
    </section>
  );
}

function EvidenceMeta({ e }: { e: Evidence }) {
  return (
    <>
      {e.ref_id && <span className="mono dim small"> {e.ref_id}</span>}
      {e.alarm_count > 0 && <span className="faint small num"> · {formatCount(e.alarm_count)} linked alarm{e.alarm_count > 1 ? 's' : ''}</span>}
    </>
  );
}

/** 影響の内訳。サークルごとと、影響の大きい加入者。 */
function Breakdown({ inc, im, view }: { inc: IncidentDetail; im: IncidentDetail['impact']; view: ImpactView | undefined }) {
  const api = useApi();
  const [all, setAll] = useState(false);
  const top = view?.top_subscribers ?? [];
  const max = im.by_circle.reduce((m, c) => Math.max(m, c.amount_over + c.amount_under), 0) || 1;
  if (im.by_circle.length === 0 && top.length === 0) return null;
  return (
    <section className="block" aria-labelledby="h-impact">
      <h2 id="h-impact">Impact</h2>
      {im.by_circle.length > 0 && (
        <table className="rows barlist">
          <thead>
            <tr>
              <th scope="col">Circle</th>
              <th scope="col" className="bar-col">
                <span className="sr-only">Share</span>
              </th>
              <th scope="col" className="r">Overcharge</th>
              <th scope="col" className="r">Leakage</th>
              <th scope="col" className="r">Subscribers</th>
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
      {top.length > 0 && !all && (
        <>
          <h3>
            Most affected subscribers <span className="dim num">top {top.length} of {formatCount(view?.affected_total)}</span>
          </h3>
          <table className="rows">
            <thead>
              <tr>
                <th scope="col">Subscriber</th>
                <th scope="col" className="r">Overcharge</th>
                <th scope="col" className="r">Leakage</th>
                <th scope="col" className="r">Findings</th>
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
      {(view?.affected_total ?? 0) > 0 && (
        <p>
          <button type="button" className="btn" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? 'Hide all subscribers' : `All ${formatCount(view?.affected_total)} subscribers`}
          </button>
        </p>
      )}
      {all && (
        <PagedList
          // 画面は上位と同じ額の順。書き出しは、たどる間に額が変わっても抜けの出ないトークンの順
          load={(after, limit, s) => api.incidentAffected(inc.incident_id, after, limit, s, 'amount')}
          exportLoad={(after, limit, s) => api.incidentAffected(inc.incident_id, after, limit, s, 'token')}
          columns={[{ label: 'Subscriber' }, { label: 'Circle' }, { label: 'Overcharge', right: true }, { label: 'Leakage', right: true }, { label: 'Findings', right: true }]}
          row={(t) => (
            <tr key={t.sub_token}>
              <th scope="row">
                <a className="mono" href={href('bill', t.sub_token)}>
                  {t.sub_token}
                </a>
              </th>
              <td className="mono">{t.circle ?? '—'}</td>
              <td className="r">
                <Amount value={t.amount_over} side="over" />
              </td>
              <td className="r">
                <Amount value={t.amount_under} side="under" />
              </td>
              <td className="r num">{formatCount(t.findings)}</td>
            </tr>
          )}
          csv={{ header: ['sub_token', 'circle', 'amount_over', 'amount_under', 'findings'], line: (t) => [t.sub_token, t.circle ?? '', t.amount_over, t.amount_under, t.findings] }}
          filename={`${inc.incident_id}-affected.csv`}
        />
      )}
    </section>
  );
}

/** 是正。出ている提案と、新しい提案の入力。 */
function Actions({
  inc,
  fulls,
  canPropose,
  open,
  setOpen,
  sectionRef,
}: {
  inc: IncidentDetail;
  fulls: Adjustment[];
  canPropose: boolean;
  open: boolean;
  setOpen: (v: boolean) => void;
  sectionRef: React.RefObject<HTMLElement | null>;
}) {
  const [doneId, setDoneId] = useState<string | null>(null);
  if (!canPropose && inc.adjustments.length === 0) return null;
  return (
    <section className="block" aria-labelledby="h-actions" ref={sectionRef}>
      <h2 id="h-actions">Adjustments</h2>
      {inc.adjustments.length === 0 && !open && !doneId && <p className="dim">None</p>}
      {inc.adjustments.length > 0 && (
        <ul className="linked">
          {inc.adjustments.map((a) => {
            // 中身(定額か、巻き戻し先の版)と進み具合は、是正そのものから(承認の画面と同じ言い方)
            const full = fulls.find((x) => x.adjustment_id === a.adjustment_id);
            return (
              <li key={a.adjustment_id} className="adj-row">
                <span>
                  <a href={`#/approvals?id=${encodeURIComponent(a.adjustment_id)}`}>{kindLabel(a.kind)}</a>
                  <span className="tag">{a.scope === 'bulk' ? 'Bulk' : 'Single'}</span>
                </span>
                <span>{full ? <Target a={full} /> : ''}</span>
                <span className="num dim r">{a.kind === 'credit' ? `${formatCount(a.subscriber_count)} sub${a.subscriber_count === 1 ? '' : 's'}` : ''}</span>
                <span className="num r">{a.kind === 'credit' ? formatAmount(a.total_amount) : ''}</span>
                <span className={adjustmentState(full ?? a).tag}>{adjustmentState(full ?? a).label}</span>
                <span className="dim small num">
                  <span className="mono">{a.requested_by}</span> · {formatTime(a.created_at)}
                  {/* 承認の画面と同じ札: あと誰の承認が要るか */}
                  {full && full.status === 'proposed' && full.missing_approvals.length > 0 && <span className="tag active">Needs {full.missing_approvals.map(roleLabel).join(', ')}</span>}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {doneId && (
        <p role="status">
          <span className="tag active">Proposed</span> <a href={`#/approvals?id=${encodeURIComponent(doneId)}`}>Open in approvals</a>
        </p>
      )}
      {open && (
        <ProposeForm
          inc={inc}
          onDone={(id) => {
            setDoneId(id);
            setOpen(false);
          }}
          onCancel={() => setOpen(false)}
        />
      )}
    </section>
  );
}

function ProposeForm({ inc, onDone, onCancel }: { inc: IncidentDetail; onDone: (id: string) => void; onCancel: () => void }) {
  const api = useApi();
  const { me } = useSession();
  const limit = myLimit(me, 'propose', 'credit', 'bulk');
  const sig = Object.fromEntries(inc.signature.map((p) => [p.column, p.value]));
  // 同じ種類の是正が承認待ち・実行中なら、その種類は選べない(重なり)。補償は、生きている一括の補償があれば選べない。
  // 既定は、選べる最初の種類
  const KINDS = ['credit', 'tariff_rollback', 'settlement_hold'] as const;
  const busyKind = (k: AdjustmentKind) =>
    inc.adjustments.some((a) =>
      a.kind === k && (k === 'credit' ? a.scope === 'bulk' && !['rejected', 'reversed', 'failed'].includes(a.status) : a.status === 'proposed' || a.status === 'approved'),
    );
  const [kind, setKind] = useState<AdjustmentKind>(KINDS.find((k) => !busyKind(k)) ?? 'credit');
  // 精算の保留は相手先の件のときだけ並べる。ほかの件では、選べるリンクとして下に置く(使わない選択肢で目を引かない)
  const holdRelevant = inc.signature.some((p) => p.column === 'partner_id') || (inc.confirmed_cause ?? inc.causes[0]?.cause) === 'partner';
  const shownKinds = KINDS.filter((k) => k !== 'settlement_hold' || holdRelevant || kind === 'settlement_hold');
  // 巻き戻しのタリフと保留の相手先。インシデントの特徴にあればそれを、無ければここで選ぶ。
  const [tariffId, setTariffId] = useState(sig.tariff_id ?? '');
  const [partnerId, setPartnerId] = useState(sig.partner_id ?? '');
  // 戻せる版は、記録にある設定の版(config_release / rollback)。サーバーの adjust.propose と同じ。
  const changes = useAsync((s) => api.tariffChanges(90, s), []);
  const tariffIds = [...new Set((changes.data ?? []).map((c) => c.tariff_id))].sort();
  const versions = [
    ...new Set((changes.data ?? []).filter((c) => c.tariff_id === tariffId && (c.kind === 'config_release' || c.kind === 'rollback')).map((c) => c.version)),
  ].sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
  const [mode, setMode] = useState<'fixed' | 'overcharged'>('overcharged');
  const [amount, setAmount] = useState('');
  const [toVersion, setToVersion] = useState('');
  const [usageDate, setUsageDate] = useState('');
  const [reason, setReason] = useState('');
  const [plan, setPlan] = useState('');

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
          ? { ...base, kind, scope: 'bulk', tariff_id: tariffId.trim(), to_version: toVersion.trim() }
          : { ...base, kind, scope: 'single', partner_id: partnerId.trim(), usage_date: usageDate },
    );
    onDone(a.adjustment_id);
  });

  const amt = Number(amount);
  // 実際に払う人数と合計は、サーバーが提案と同じ計算で数える(取り漏れだけの人と、単発で払い済みの人を除く)
  const ready = kind === 'credit' && (mode === 'overcharged' || amt > 0);
  const preview = useAsync((s) => (ready ? api.creditPreview(inc.incident_id, mode, mode === 'fixed' ? amt : null, s) : Promise.resolve(null)), [ready, mode, amount]);
  const pv = preview.data ?? null;
  const total = pv ? pv.total_amount : null;
  const overlapping = (pv?.overlapping_adjustments.length ?? 0) > 0;
  const allAdj = useAsync((s) => (kind === 'settlement_hold' ? api.adjustments(s) : Promise.resolve([] as Adjustment[])), [kind]);
  const sameHold = (allAdj.data ?? []).filter(
    (a) =>
      a.kind === 'settlement_hold' &&
      !['rejected', 'reversed', 'failed'].includes(a.status) &&
      String((a.params as Record<string, unknown>).partner_id ?? '') === partnerId.trim() &&
      String((a.params as Record<string, unknown>).usage_date ?? '') === usageDate,
  );
  // 送れるのは、要る欄がそろったときだけ(ほかの書式と同じく、満たすまで押せない)
  const complete =
    reason.trim().length >= 10 &&
    plan.trim().length >= 10 &&
    (kind === 'credit'
      ? (mode === 'overcharged' || amt > 0) && !overlapping && !(pv !== null && !pv.within_my_limit)
      : kind === 'tariff_rollback'
        ? tariffId.trim() !== '' && toVersion.trim() !== ''
        : partnerId.trim() !== '' && usageDate !== '' && allAdj.data !== undefined && !allAdj.loading && sameHold.length === 0);
  // 送れない間は、次にすることを文で(何が足りないかを、利用者の手の言葉で)
  const missing = [
    reason.trim().length < 10 && 'write a reason (10+ characters)',
    plan.trim().length < 10 && 'write a rollback plan (10+ characters)',
    kind === 'credit' && mode === 'fixed' && !(amt > 0) && 'enter an amount',
    kind === 'credit' && overlapping && 'wait for the open bulk credit',
    kind === 'credit' && pv !== null && !pv.within_my_limit && 'lower the amount to your limit',
    kind === 'tariff_rollback' && (!tariffId.trim() || !toVersion.trim()) && 'pick a tariff and version',
    kind === 'settlement_hold' && (!partnerId.trim() || !usageDate) && 'pick a partner and usage date',
    kind === 'settlement_hold' && partnerId.trim() && usageDate && (allAdj.data === undefined || allAdj.loading) && 'wait while existing holds are checked',
    kind === 'settlement_hold' && sameHold.length > 0 && 'pick another partner or date',
  ].filter(Boolean) as string[];
  const needs = requiredApprovals(kind, kind === 'settlement_hold' ? 'single' : 'bulk');

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void submit.run();
  }

  return (
    <form className="form wide" onSubmit={onSubmit}>
      {!inc.confirmed_cause && inc.causes.length > 0 && (
        <p className="notice warn" role="note">
          <strong>The cause is not confirmed</strong>
          <span>Approvers see this proposal as based on a likely {causeLabel(inc.causes[0]!.cause)}.</span>
          <a href="#h-causes" onClick={(e) => (e.preventDefault(), document.getElementById('h-causes')?.scrollIntoView({ behavior: 'smooth' }))}>
            Confirm the cause
          </a>
        </p>
      )}
      <div className="segmented" role="radiogroup" aria-label="Type">
        {shownKinds.map((k) => (
          <button
            key={k}
            type="button"
            role="radio"
            aria-checked={kind === k}
            className={kind === k ? 'on' : ''}
            disabled={busyKind(k)}
            onClick={() => setKind(k)}
          >
            {kindLabel(k)}
            {busyKind(k) && <span> · {statusLabel(inc.adjustments.find((a) => a.kind === k && a.status !== 'rejected')?.status ?? 'proposed')}</span>}
          </button>
        ))}
      </div>
      {!shownKinds.includes('settlement_hold') && (
        <button type="button" className="btn quiet small-btn" onClick={() => setKind('settlement_hold')}>
          Settlement hold…
        </button>
      )}
      {kind === 'credit' && (
        <>
          <div className="segmented" role="radiogroup" aria-label="Amount">
            <button type="button" role="radio" aria-checked={mode === 'overcharged'} className={mode === 'overcharged' ? 'on' : ''} onClick={() => setMode('overcharged')}>
              Refund each overcharge
            </button>
            <button type="button" role="radio" aria-checked={mode === 'fixed'} className={mode === 'fixed' ? 'on' : ''} onClick={() => setMode('fixed')}>
              Fixed amount
            </button>
          </div>
          {mode === 'fixed' && (
            <label>
              ₹ per subscriber
              <input type="number" min="0.01" max="100000" step="0.01" inputMode="decimal" required value={amount} onChange={(e) => setAmount(e.target.value)} />
            </label>
          )}
          <dl className="figures compact">
            <div>
              <dt>Subscribers to credit</dt>
              <dd className="num">
                {pv ? formatCount(pv.subscriber_count) : '—'}
                {/* 影響の人数との差は、理由ごとに(取り漏れだけの人、単発で払い済みの人) */}
                {pv && inc.impact.subscribers > pv.overcharged_subscribers && (
                  <span className="tag">{formatCount(inc.impact.subscribers - pv.overcharged_subscribers)} leakage only</span>
                )}
                {pv?.netted && pv.netted.subscribers > 0 && <span className="tag">{formatCount(pv.netted.subscribers)} already paid</span>}
              </dd>
            </div>
            <div>
              <dt>Total</dt>
              <dd className="num">
                {total === null ? '—' : formatAmount(total)}
                {pv && !pv.within_my_limit && <span className="tag attn">Over your limit</span>}
              </dd>
            </div>
            {limit !== undefined && (
              <div>
                <dt>Your limit</dt>
                <dd className="num">
                  {limit === null
                    ? 'Not allowed'
                    : `${limit.per === null ? 'any' : formatAmount(limit.per)} each · ${limit.total === null ? 'any' : formatAmount(limit.total)} total`}
                </dd>
              </div>
            )}
          </dl>
          {overlapping && (
            <p className="notice warn" role="note">
              <strong>A bulk credit for this incident is already open</strong>
              {pv!.overlapping_adjustments.map((id) => (
                <a key={id} href={`#/approvals?id=${encodeURIComponent(id)}`}>
                  Open in approvals
                </a>
              ))}
            </p>
          )}
          <InlineError error={preview.error} />
        </>
      )}
      {kind === 'tariff_rollback' && (
        <div className="form-row">
          <label>
            Tariff
            {sig.tariff_id ? (
              <input className="mono" value={tariffId} readOnly />
            ) : (
              <select
                required
                value={tariffId}
                onChange={(e) => {
                  setTariffId(e.target.value);
                  setToVersion('');
                }}
              >
                <option value="">Choose</option>
                {tariffIds.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            )}
          </label>
          <label>
            Roll back to version
            <input
              required
              list="rollback-versions"
              value={toVersion}
              onChange={(e) => setToVersion(e.target.value)}
              maxLength={32}
              pattern="[A-Za-z0-9_.\-]{1,32}"
              placeholder={versions[1] ?? versions[0] ?? ''}
            />
            <datalist id="rollback-versions">
              {versions.map((v) => (
                <option key={v} value={v} />
              ))}
            </datalist>
          </label>
          {versions.length > 0 && (
            <p className="small dim">
              Recorded <span className="mono">{versions.join(' · ')}</span>
            </p>
          )}
        </div>
      )}
      {kind === 'settlement_hold' && (
        <div className="form-row">
          <label>
            Partner
            <input className="mono" required value={partnerId} readOnly={!!sig.partner_id} onChange={(e) => setPartnerId(e.target.value)} pattern="[A-Za-z0-9_.\-]{1,32}" />
          </label>
          <label>
            Usage date
            <input type="date" required value={usageDate} onChange={(e) => setUsageDate(e.target.value)} />
          </label>
          {inc.impact.amount_under > 0 && (
            <dl className="figures compact">
              <div>
                <dt>Incident leakage</dt>
                <dd className="num">
                  <span className="under">{formatAmount(inc.impact.amount_under)}</span>{' '}
                  <span className="dim small">· {formatCount(inc.impact.subscribers)} subscribers</span>
                </dd>
              </div>
            </dl>
          )}
          {sameHold.length > 0 && (
            <p className="notice attn" role="note">
              <strong>
                {partnerId.trim()} · {usageDate} is already held
              </strong>
              {sameHold.map((a) => (
                <a key={a.adjustment_id} href={`#/approvals?id=${encodeURIComponent(a.adjustment_id)}`}>
                  {a.incident_id ?? 'Open'} · {statusLabel(a.status)}
                </a>
              ))}
            </p>
          )}
        </div>
      )}
      <label>
        <span>
          Reason
          <span className="req"> · 10+ characters</span>
        </span>
        <textarea required rows={2} minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <label>
        <span>
          Rollback plan
          <span className="req"> · 10+ characters</span>
        </span>
        <textarea required rows={2} minLength={10} maxLength={1000} value={plan} onChange={(e) => setPlan(e.target.value)} />
      </label>
      <p className="small">
        <span className="dim">Approved by ·</span> {needs.map(roleLabel).join(' + ')}
      </p>
      <InlineError error={submit.error} />
      <div className="actions">
        {!complete && missing.length > 0 && (
          <span className="why-not" id="propose-why">
            To submit, {missing.join(', ')}
          </span>
        )}
        <button type="submit" className="btn primary" disabled={submit.busy || !complete} aria-describedby={!complete ? 'propose-why' : undefined}>
          {submit.busy ? 'Submitting' : 'Submit for approval'}
        </button>
        <button type="button" className="btn quiet" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Alarms({ incidentId, alarms, total }: { incidentId: string; alarms: Alarm[]; total: number }) {
  const api = useApi();
  // 詳細が返すのは 500 件まで。それより多いときは、全部をページ送りで読む
  const partial = alarms.length < total;
  const columns = [
    { label: 'Control' },
    { label: 'Window (UTC)' },
    { label: 'Records', right: true },
    { label: 'Subscribers', right: true },
    { label: 'Overcharge', right: true },
    { label: 'Leakage', right: true },
    { label: 'Sample records' },
  ];
  const row = (a: Alarm) => (
    <tr key={a.alarm_id} className={a.status === 'cleared' ? 'cleared' : undefined}>
      <th scope="row">
        {controlLabel(a.control)}
        {a.status === 'cleared' && <span className="tag">Cleared</span>}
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
  );
  return (
    <details className="block fold">
      <summary>
        <h2>Alarms</h2>
        <span className="dim num">{formatCount(partial ? total : alarms.length)}</span>
      </summary>
      {partial ? (
        <PagedList
          load={(after, limit, s) => api.incidentAlarms(incidentId, after, limit, s)}
          columns={columns}
          row={row}
          csv={{
            header: ['alarm_id', 'control', 'bucket_start', 'records', 'subscribers', 'amount_over', 'amount_under', 'status'],
            line: (a) => [a.alarm_id, a.control, a.bucket_start, a.count, a.subscribers, a.amount_over, a.amount_under, a.status],
          }}
          filename={`${incidentId}-alarms.csv`}
        />
      ) : alarms.length === 0 ? (
        <Empty>None</Empty>
      ) : (
        <table className="rows">
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.label} scope="col" className={c.right ? 'r' : undefined}>
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>{alarms.map(row)}</tbody>
        </table>
      )}
    </details>
  );
}

const CHANGE_KIND: Record<string, string> = { document: 'Document revision', config_release: 'Config release', rollback: 'Rollback' };

function TariffChanges({ inc }: { inc: IncidentDetail }) {
  const api = useApi();
  const state = useAsync((s) => api.tariffChanges(7, s), []);
  const first = Date.parse(inc.first_alarm_at);
  const sigTariff = inc.signature.find((p) => p.column === 'tariff_id')?.value;
  const n = state.data?.length;

  return (
    <details className="block fold">
      <summary>
        <h2>Tariff changes · 7 days</h2>
        {n !== undefined && <span className="dim num">{formatCount(n)}</span>}
      </summary>
      <Async state={state} isEmpty={(d) => d.length === 0} empty="None">
        {(list) => (
          <table className="rows">
            <thead>
              <tr>
                <th scope="col">Tariff</th>
                <th scope="col">Change</th>
                <th scope="col">Version</th>
                <th scope="col">Time (UTC)</th>
                <th scope="col">vs first alarm</th>
                <th scope="col" className="opt-source">Source</th>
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
                        {t.tariff_name && <span className="dim small tariff-name">{t.tariff_name}</span>}
                        {sigTariff === t.tariff_id && <span className="tag">This incident</span>}
                      </th>
                      <td className="nw">{CHANGE_KIND[t.kind] ?? t.kind}</td>
                      <td className="mono">{t.version}</td>
                      <td className="num">{formatTime(t.changed_at)}</td>
                      <td className="num">{Number.isFinite(diffMin) ? (diffMin >= 0 ? `${formatSpan(diffMin)} before` : `${formatSpan(-diffMin)} after`) : '—'}</td>
                      <td className="mono dim small opt-source">{t.source}</td>
                    </tr>
                  );
                })}
            </tbody>
          </table>
        )}
      </Async>
    </details>
  );
}

function formatSpan(min: number): string {
  if (min < 60) return `${min}m`;
  if (min < 2880) return `${Math.floor(min / 60)}h${min % 60 ? ` ${min % 60}m` : ''}`;
  return `${Math.floor(min / 1440)}d`;
}

/** Copilot の問いの候補。最有力の原因に合う問いを3つ目に。閉じた件には出さない。 */
function suggestionsFor(inc: IncidentDetail): string[] {
  if (inc.status === 'closed') return ['Why was this incident closed?', ...(inc.adjustments.length ? ['What did the adjustments change?'] : [])];
  if (inc.status === 'merged') return [];
  const cause = inc.confirmed_cause ?? inc.causes[0]?.cause;
  const third: Record<string, string> = {
    tariff: 'Which tariff changes in the last 7 days match?',
    // 仲介は、重複か欠損かで聞くことが違う(アラームの種類で分ける)
    mediation: inc.alarms.some((a) => a.control === 'DUPLICATE_CHARGE') ? 'Which files or elements sent the duplicates?' : 'Which network element or files are missing?',
    partner: 'How do the partner counts differ from ours?',
    fraud: 'Which subscribers or cells drive the usage?',
  };
  return ['What is the root cause and the evidence?', 'Who is affected and how much?', ...(cause && third[cause] ? [third[cause]] : [])];
}
