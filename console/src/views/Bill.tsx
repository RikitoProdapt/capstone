// 請求。お客様対応が「請求は正しいか、補償するか」を決める画面。
// 並び: 加入者(見出し、解除・補償の操作) → 期間の合計 → 説明(主役) → 利用の内訳 → 記録の時系列。
// 加入者はトークンで引く。平文は、権限のある人が理由を添えて解除したときだけ、30 秒だけ見える。
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import type { Bill, BillComplaint, BillCredit, CopilotReply } from '../api/types';
import { href, navigate, useAction, useApi, useAsync, useSession } from '../lib/app';
import { causeLabel, controlLabel, formatAmount, formatCount, formatQuantity, formatSignedAmount, formatTime, statusLabel, statusTag } from '../lib/format';
import { canUnmask, hasRole, myLimit, seesFullBill, visibleViews } from '../lib/logic';
import { Answer, Async, InlineError, PageHead } from '../components/bits';

export function BillView({ token }: { token: string }) {
  const [input, setInput] = useState(token);
  useEffect(() => setInput(token), [token]);

  function lookup(e: FormEvent) {
    e.preventDefault();
    const t = input.trim();
    if (t) navigate(href('bill', t));
  }

  return (
    <>
      <PageHead
        title="Bills"
        right={
          <form className="lookup-inline" onSubmit={lookup} role="search">
            <label htmlFor="sub-token" className="sr-only">
              Subscriber token
            </label>
            <input
              id="sub-token"
              className="mono"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              pattern="[0-9]{2}XX-CIRCLE[0-9]{2}-SUB_[A-Z2-7]{12}"
              title="Subscriber token"
              spellCheck={false}
              autoComplete="off"
              required
            />
            <button type="submit" className="btn">
              Open
            </button>
          </form>
        }
      />
      {token && <BillBody key={token} token={token} />}
    </>
  );
}

type Line =
  | { t: string; kind: 'usage'; id: string; main: string; sub: string; amount: number | null }
  | { t: string; kind: 'recharge'; id: string; main: string; sub: string; amount: number }
  | { t: string; kind: 'finding'; id: string; main: string; sub: string; amount: number | null };

function timeline(b: Bill): Line[] {
  const lines: Line[] = [
    ...b.usage.map(
      (u): Line => ({
        t: u.start_time,
        kind: 'usage',
        id: u.record_id,
        main: `${u.service} · ${u.rating_group} · ${formatQuantity(u.quantity, u.unit)}`,
        sub: [u.tariff_id, u.cell_cluster].filter(Boolean).join(' · '),
        amount: u.rated_amount,
      }),
    ),
    ...b.recharges.map(
      (r): Line => ({
        t: r.ts,
        kind: 'recharge',
        id: r.recharge_id,
        main: `Recharge · ${r.channel}`,
        sub: `Balance ${formatAmount(r.balance_before)} → ${formatAmount(r.balance_after)}`,
        amount: r.amount,
      }),
    ),
    ...b.findings.map(
      (f): Line => ({
        t: f.event_time,
        kind: 'finding',
        id: f.finding_id,
        main: controlLabel(f.control),
        sub: `${f.ref_id} · expected ${formatAmount(f.expected)} · charged ${formatAmount(f.actual)}`,
        amount: f.delta,
      }),
    ),
  ];
  return lines.sort((a, b2) => b2.t.localeCompare(a.t) || a.kind.localeCompare(b2.kind));
}

const KIND_LABEL = { usage: 'Usage', recharge: 'Recharge', finding: 'Finding' } as const;

function BillBody({ token }: { token: string }) {
  const api = useApi();
  const { me } = useSession();
  const full = seesFullBill(me);
  // partner / retail は、自分の経路のチャージの状況だけ。利用の履歴と位置は取りに行かない。
  // 期間は空ならサーバーの既定(直近 7 日)。
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const state = useAsync(
    (s) => (full ? api.bill(token, s, { date_from: from || undefined, date_to: to || undefined }) : api.recharges(token, s)),
    [token, full, from, to],
  );
  const lines = useMemo(() => (state.data ? timeline(state.data) : []), [state.data]);
  // 検査が指した記録(例: 二重課金の2件目)
  const flagged = useMemo(() => new Set((state.data?.findings ?? []).map((f) => f.ref_id)), [state.data]);
  const [crediting, setCrediting] = useState(false);
  // 担当外の circle は、サーバーが拒否して監査に残す。画面は、なぜかを添える
  const tokenCircle = /CIRCLE\d{2}/.exec(token)?.[0];
  const otherCircle =
    me.circle && !token.includes(me.circle) ? `Outside your circle (${me.circle}). Transfer the caller to the ${tokenCircle ?? 'right'} desk.` : undefined;

  return (
    <Async state={state} errorHint={otherCircle}>
      {(b) => {
        const canCredit = !b.recharges_only && hasRole(me, 'care_agent', 'ra_analyst', 'fraud_investigator');
        return (
          <>
            <section className="block sub-head" aria-labelledby="h-sub">
              <div>
                <h2 id="h-sub" className="mono">
                  {b.sub_token}
                </h2>
                <p className="dim num">
                  {b.circle ?? /CIRCLE\d{2}/.exec(b.sub_token)?.[0] ?? '—'}
                  {b.recharges_only && b.period && ` · ${formatTime(b.period.from)} – ${formatTime(b.period.to)} UTC`}
                  {b.recharges_only && <span className="tag">Recharges only</span>}
                </p>
                {/* 本人の確認(B1)は番号と所属の下の行。開いても、番号と右の操作の位置は動かない */}
                {canUnmask(me) && (
                  <div className="unmask-row">
                    <Unmask token={b.sub_token} />
                  </div>
                )}
              </div>
              <div className="head-actions">
                {!b.recharges_only && (
                  <span className="period">
                    <span className="dim small">Period (UTC)</span>
                    <label className="sr-only" htmlFor="bill-from">
                      From
                    </label>
                    <input id="bill-from" type="date" value={from || b.period?.from.slice(0, 10) || ''} max={to || undefined} onChange={(e) => setFrom(e.target.value)} />
                    <span aria-hidden="true">–</span>
                    <label className="sr-only" htmlFor="bill-to">
                      To
                    </label>
                    <input id="bill-to" type="date" value={to || b.period?.to.slice(0, 10) || ''} min={from || undefined} onChange={(e) => setTo(e.target.value)} />
                  </span>
                )}
                {canCredit && !crediting && (
                  <button type="button" className="btn" onClick={() => setCrediting(true)}>
                    Propose credit
                  </button>
                )}
              </div>
            </section>
            {b.totals && (
              <section className="block lead" aria-label="Totals">
                <dl className="figures">
                  <div>
                    <dt>Charged · {formatCount(b.totals.usage_records)} records</dt>
                    <dd className="num">{formatAmount(b.totals.charged_amount)}</dd>
                  </div>
                  <div>
                    <dt>Recharged · {formatCount(b.totals.recharge_count)}</dt>
                    <dd className="num">{formatAmount(b.totals.recharged_amount)}</dd>
                  </div>
                  <div>
                    {/* 主役の数字は、まだ返していない取りすぎ。払い済みは済みの札で添える */}
                    <dt>{refunded(b) > 0 ? 'Overcharge outstanding' : 'Overcharge'}</dt>
                    <dd className="num">
                      {owed(b) > 0 ? <span className="over">{formatAmount(owed(b))}</span> : <span className="faint">—</span>}
                      {refunded(b) > 0 && <span className="tag ok">Refunded {formatAmount(Math.min(refunded(b), b.totals.overcharged))}</span>}
                    </dd>
                  </div>
                  <div>
                    <dt>Undercharge</dt>
                    <dd className="num">{b.totals.undercharged ? <span className="under">{formatAmount(b.totals.undercharged)}</span> : <span className="faint">—</span>}</dd>
                  </div>
                </dl>
              </section>
            )}
            {b.complaints.length > 0 && <Complaints complaints={b.complaints} />}
            {b.credits && b.credits.length > 0 && <Credits credits={b.credits} />}
            {crediting && <SingleCredit bill={b} onClose={() => setCrediting(false)} />}
            {!b.recharges_only && (
              <Explain token={b.sub_token} />
            )}
            {b.usage_summary.length > 0 && (
              <section className="block" aria-labelledby="h-usage">
                <h2 id="h-usage">Usage by service</h2>
                <table className="rows">
                  <thead>
                    <tr>
                      <th scope="col">Service</th>
                      <th scope="col">Rating group</th>
                      <th scope="col">Tariff</th>
                      <th scope="col" className="r">Records</th>
                      <th scope="col" className="r">Volume</th>
                      <th scope="col" className="r">Unrated</th>
                      <th scope="col" className="r">Amount</th>
                    </tr>
                  </thead>
                  <tbody>
                    {b.usage_summary.map((g) => (
                      <tr key={g.service + g.rating_group + g.tariff_id}>
                        <th scope="row">{g.service}</th>
                        <td>{g.rating_group}</td>
                        <td className="mono">{g.tariff_id}</td>
                        <td className="r num">{formatCount(g.count)}</td>
                        <td className="r num">{formatQuantity(g.quantity, g.unit)}</td>
                        <td className="r num">{g.unrated ? <span className="bad">{formatCount(g.unrated)}</span> : <span className="faint">—</span>}</td>
                        <td className="r num">{formatAmount(g.amount)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
            <section className="block" aria-labelledby="h-tl">
              <h2 id="h-tl">
                {b.recharges_only ? 'Recharges' : 'Activity'}
                {b.usage_truncated && <span className="tag">Latest {formatCount(b.usage.length)} usage records</span>}
              </h2>
              {lines.length === 0 ? (
                <p className="dim">No records</p>
              ) : (
                <table className="rows timeline">
                  <thead>
                    <tr>
                      <th scope="col">Time (UTC)</th>
                      <th scope="col">Type</th>
                      <th scope="col">Detail</th>
                      <th scope="col">Record</th>
                      <th scope="col" className="r">Amount</th>
                    </tr>
                  </thead>
                  <tbody>
                    {lines.map((l) => (
                      <tr key={l.kind + l.id} className={`k-${l.kind}`}>
                        <td className="num">{formatTime(l.t)}</td>
                        <td>
                          {l.kind === 'finding' ? <span className="tag attn">{KIND_LABEL[l.kind]}</span> : KIND_LABEL[l.kind]}
                          {l.kind === 'usage' && flagged.has(l.id) && <span className="tag warn">Flagged</span>}
                        </td>
                        <td>
                          {l.main}
                          <div className="dim small">{l.sub}</div>
                        </td>
                        <td className="mono dim small">{l.id}</td>
                        <td className="r num">
                          {l.kind === 'finding' ? (
                            <span className={l.amount && l.amount > 0 ? 'over' : l.amount && l.amount < 0 ? 'under' : ''}>{formatSignedAmount(l.amount)}</span>
                          ) : l.kind === 'recharge' ? (
                            formatSignedAmount(l.amount)
                          ) : l.amount === null ? (
                            <span className="bad">Unrated</span>
                          ) : (
                            formatAmount(l.amount)
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          </>
        );
      }}
    </Async>
  );
}

function Explain({ token }: { token: string }) {
  const api = useApi();
  const [question, setQuestion] = useState('');
  const [result, setResult] = useState<CopilotReply | null>(null);
  const explain = useAction(async () => {
    setResult(await api.explain(token, question.trim()));
  });

  return (
    <section className="block ai-block" aria-labelledby="h-explain">
      <h2 id="h-explain">Explain this bill</h2>
      <form
        className="explain-form"
        onSubmit={(e) => {
          e.preventDefault();
          void explain.run();
        }}
      >
        <label className="sr-only" htmlFor="explain-q">
          Customer's complaint
        </label>
        <input id="explain-q" maxLength={500} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Customer says ₹199 was deducted twice yesterday" />
        {/* 答えが出たら、次の一手は下書きの確認。Explain は主にしない */}
        <button type="submit" className={`btn${result ? '' : ' primary'}`} disabled={explain.busy}>
          {explain.busy ? 'Checking records' : result ? 'Explain again' : 'Explain'}
        </button>
      </form>
      <InlineError error={explain.error} />
      {result && (
        <div className="explanation" aria-live="polite">
          <Answer reply={result} />
        </div>
      )}
    </section>
  );
}

const SHOW_SECONDS = 30;

/** 解除。理由が要る。平文は state にだけ置き、30 秒で消す。保存もログ出力もしない。 */
export function Unmask({ token, label = 'Unmask' }: { token: string; label?: string }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [clear, setClear] = useState<string | null>(null);
  const [left, setLeft] = useState(0);
  const unmask = useAction(async () => {
    const r = await api.unmask(token, reason.trim());
    setClear(r.clear);
    setLeft(SHOW_SECONDS);
    setReason('');
    setOpen(false);
  });

  useEffect(() => {
    if (clear === null) return;
    const id = setInterval(() => setLeft((s) => s - 1), 1000);
    return () => clearInterval(id);
  }, [clear]);
  useEffect(() => {
    if (clear !== null && left <= 0) setClear(null);
  }, [clear, left]);

  if (clear !== null) {
    return (
      <div className="unmask" role="status">
        <span className="mono clear-value">{clear}</span>
        <span className="dim small num">{left}s</span>
        <button type="button" className="btn quiet" onClick={() => setClear(null)}>
          Hide
        </button>
      </div>
    );
  }
  if (!open)
    return (
      <button type="button" className="btn quiet" onClick={() => setOpen(true)}>
        {label}
      </button>
    );
  return (
    <form
      className="unmask"
      onSubmit={(e) => {
        e.preventDefault();
        void unmask.run();
      }}
    >
      {/* 見える見出しに、押すのに要るものを出す(打ち始めても消えない)。条件を満たすまで押せない */}
      <label htmlFor="unmask-reason" className="unmask-label">
        Reason <span className="req">· 10+ characters · audited</span>
      </label>
      <input id="unmask-reason" required minLength={10} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
      <button type="submit" className="btn" disabled={unmask.busy || reason.trim().length < 10}>
        Unmask
      </button>
      <button type="button" className="btn quiet" onClick={() => setOpen(false)}>
        Cancel
      </button>
      <InlineError error={unmask.error} />
    </form>
  );
}

function SingleCredit({ bill, onClose }: { bill: Bill; onClose: () => void }) {
  const token = bill.sub_token;
  const api = useApi();
  const { me } = useSession();
  const limit = myLimit(me, 'propose', 'credit', 'single');
  const cap = limit ? (limit.per === null ? limit.total : limit.total === null ? limit.per : Math.min(limit.per, limit.total)) : null;
  const [amount, setAmount] = useState(coveringBulk(bill).length === 0 && owed(bill) > 0 ? String(owed(bill)) : '');
  const [reason, setReason] = useState('');
  const [separate, setSeparate] = useState(false);
  const covering = coveringBulk(bill);
  const [doneId, setDoneId] = useState<string | null>(null);
  const submit = useAction(async () => {
    const a = await api.propose({
      kind: 'credit',
      scope: 'single',
      sub_token: token,
      ...(separate ? { separate: true } : {}),
      amount: Number(amount),
      amount_mode: 'fixed',
      reason: reason.trim(),
      rollback_plan: 'Reverse the same amount through the OCS if needed.',
      // 根拠は、この加入者の検査結果。無ければ、見ている請求そのもの。
      evidence: bill.findings.length
        ? bill.findings.slice(0, 20).map((f) => ({ type: 'finding', ref: f.finding_id, note: f.control }))
        : [{ type: 'subscriber_bill', ref: token }],
    });
    setDoneId(a.adjustment_id);
  });

  return (
    <section className="block next" aria-labelledby="h-credit">
      <h2 id="h-credit">Credit</h2>
      {doneId ? (
        <p role="status">
          <span className="tag active">Proposed</span> <a href={`#/approvals?id=${encodeURIComponent(doneId)}`}>Open in approvals</a>{' '}
          <button type="button" className="btn quiet" onClick={onClose}>
            Close
          </button>
        </p>
      ) : (
        <form
          className="form"
          onSubmit={(e) => {
            e.preventDefault();
            void submit.run();
          }}
        >
          {covering.length > 0 && <CoveredNotice covering={covering} separate={separate} setSeparate={setSeparate} />}
          <label>
            {cap !== null ? `Amount (₹) · limit ${formatAmount(cap)}` : 'Amount (₹)'}
            <input type="number" min="0.01" max={cap ?? 100000} step="0.01" required value={amount} onChange={(e) => setAmount(e.target.value)} />
          </label>
          <label>
            <span>
              Reason
              <span className="req"> · 10+ characters</span>
            </span>
            <textarea required rows={2} minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <InlineError error={submit.error} />
          <div className="actions">
            <button type="submit" className="btn primary" disabled={submit.busy || (covering.length > 0 && !separate)}>
              Submit for approval
            </button>
            <button type="button" className="btn quiet" onClick={onClose}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

const PAY_STATE: Record<BillCredit['state'], { text: string; tone: string }> = {
  pending: { text: 'Not paid yet', tone: '' },
  done: { text: 'Paid', tone: ' ok' },
  failed: { text: 'Failed', tone: ' attn' },
  held: { text: 'Held', tone: ' warn' },
  reversed: { text: 'Reversed', tone: '' },
};

/** 補償で払い終えた額(一括も単発も)。 */
function refunded(bill: Bill): number {
  return (bill.credits ?? []).filter((c) => c.live && c.state === 'done').reduce((t, c) => t + c.amount, 0);
}

/** まだ返していない取りすぎ。 */
function owed(bill: Bill): number {
  return Math.max(0, (bill.totals?.overcharged ?? 0) - refunded(bill));
}

/** 一括の補償で、取りすぎの分を返す(返した)もの。単発で返すと二重になる。 */
export function coveringBulk(bill: Bill): BillCredit[] {
  return (bill.credits ?? []).filter((c) => c.live && c.scope === 'bulk');
}

// 苦情の状態(ADR 0012)。お客様対応が「原因は確定した / 補償は済んだ」と答える材料。CRM にも同じ状態を送っている
const COMPLAINT_STATE: Record<BillComplaint['status'], { text: string; tone: string }> = {
  cause_confirmed: { text: 'Cause confirmed', tone: ' active' },
  credited: { text: 'Credited', tone: ' ok' },
  withdrawn: { text: 'Cause withdrawn', tone: ' warn' },
};

function Complaints({ complaints }: { complaints: BillComplaint[] }) {
  const { me } = useSession();
  const readsIncidents = visibleViews(me).includes('incidents');
  return (
    <section className="block" aria-labelledby="h-complaints">
      <h2 id="h-complaints">Complaints linked to a known issue</h2>
      <table className="rows">
        <thead>
          <tr>
            <th scope="col">Complaint</th>
            <th scope="col">Incident · cause</th>
            <th scope="col">Status</th>
            <th scope="col">Why it is linked</th>
          </tr>
        </thead>
        <tbody>
          {complaints.map((c) => (
            <tr key={c.complaint_id + c.incident_id}>
              <th scope="row">
                <span className="mono">{c.complaint_id}</span>
                {c.received_on && <div className="dim small num">received {c.received_on}</div>}
              </th>
              <td>
                {readsIncidents ? <a className="mono" href={href(`#/incidents/${encodeURIComponent(c.incident_id)}`)}>{c.incident_id}</a> : <span className="mono">{c.incident_id}</span>}
                <div className="small">{causeLabel(c.cause)}</div>
              </td>
              <td>
                {/* 判定待ちは、この障害の苦情かどうかをまだ読んでいる(数十秒で決まる) */}
                {c.related === null ? <span className="tag">Being checked</span> : <span className={`tag${COMPLAINT_STATE[c.status].tone}`}>{COMPLAINT_STATE[c.status].text}</span>}
              </td>
              <td className="dim small">{c.related_reason ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Credits({ credits }: { credits: BillCredit[] }) {
  const { me } = useSession();
  const readsIncidents = visibleViews(me).includes('incidents');
  return (
    <section className="block" aria-labelledby="h-credits">
      <h2 id="h-credits">Credits to this subscriber</h2>
      <table className="rows">
        <thead>
          <tr>
            <th scope="col">Credit</th>
            <th scope="col">Incident</th>
            <th scope="col">Status</th>
            <th scope="col" className="r">Amount</th>
          </tr>
        </thead>
        <tbody>
          {credits.map((c) => (
            <tr key={c.adjustment_id} className={c.live ? '' : 'dead'}>
              <th scope="row">
                {c.scope === 'bulk' ? 'Bulk' : 'Single'} <span className="dim small num">{formatTime(c.created_at)}</span>
                {c.separate && <span className="tag">Separate issue</span>}
              </th>
              <td className="mono">
                {c.incident_id ? readsIncidents ? <a href={href(`#/incidents/${encodeURIComponent(c.incident_id)}`)}>{c.incident_id}</a> : c.incident_id : <span className="faint">—</span>}
              </td>
              <td>
                {c.status === 'proposed' || c.status === 'approved' ? (
                  <span className={statusTag(c.status)}>{c.status === 'proposed' ? 'Awaiting approval' : 'Approved'}</span>
                ) : c.live ? (
                  <span className={`tag${PAY_STATE[c.state].tone}`}>{PAY_STATE[c.state].text}</span>
                ) : (
                  <span className={statusTag(c.status)}>{statusLabel(c.status)}</span>
                )}
              </td>
              <td className="r num">
                <span className={c.live ? '' : 'faint'}>{formatAmount(c.amount)}</span>
                {c.netted > 0 && <div className="dim small">after {formatAmount(c.netted)} already paid</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

const PAID: Record<BillCredit['state'], string> = { pending: 'Not paid yet', done: 'Paid', failed: 'Failed', held: 'Held', reversed: 'Reversed' };

/** 一括の補償が覆っている加入者への単発: 別件と印を付けたときだけ出せる(サーバーの separate)。 */
export function CoveredNotice({ covering, separate, setSeparate }: { covering: BillCredit[]; separate: boolean; setSeparate: (v: boolean) => void }) {
  return (
    <div className="notice warn" role="note">
      <strong>Already covered by a bulk credit</strong>
      <span>{covering.map((c) => `${c.incident_id ?? 'Bulk'} · ${formatAmount(c.amount)} · ${PAID[c.state]}`).join(', ')}</span>
      <label className="check">
        <input type="checkbox" checked={separate} onChange={(e) => setSeparate(e.target.checked)} />
        This is a separate issue
      </label>
    </div>
  );
}
