// 請求の説明。加入者はトークンで引く。平文は、権限のある人が理由を添えて解除したときだけ、短い間だけ見える。
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import type { Bill, CopilotReply } from '../api/types';
import { href, navigate, useAction, useApi, useAsync, useSession } from '../lib/app';
import { controlLabel, formatAmount, formatCount, formatQuantity, formatSignedAmount, formatTime } from '../lib/format';
import { canUnmask, hasRole, seesFullBill } from '../lib/logic';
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
      <PageHead title="請求の説明" sub="加入者のトークンで引きます。電話番号そのものは、この画面にも検索にも入れません。" />
      <form className="lookup" onSubmit={lookup} role="search">
        <label htmlFor="sub-token">加入者トークン</label>
        <input
          id="sub-token"
          className="mono"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="98XX-CIRCLE07-SUB_…"
          pattern="[0-9]{2}XX-CIRCLE[0-9]{2}-SUB_[A-Z2-7]{12}"
          title="98XX-CIRCLE07-SUB_… の形のトークン"
          spellCheck={false}
          autoComplete="off"
          required
        />
        <button type="submit" className="btn">
          引く
        </button>
      </form>
      {token ? <BillBody key={token} token={token} /> : <p className="state dim">トークンを入れると、利用・チャージ・検査結果を時刻の順に並べます。</p>}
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
        main: `${u.service} ・ ${u.rating_group} ・ ${formatQuantity(u.quantity, u.unit)}`,
        sub: [u.tariff_id, u.cell_cluster].filter(Boolean).join(' ・ '),
        amount: u.rated_amount,
      }),
    ),
    ...b.recharges.map(
      (r): Line => ({
        t: r.ts,
        kind: 'recharge',
        id: r.recharge_id,
        main: `チャージ(${r.channel})`,
        sub: `残高 ${formatAmount(r.balance_before)} → ${formatAmount(r.balance_after)}`,
        amount: r.amount,
      }),
    ),
    ...b.findings.map(
      (f): Line => ({
        t: f.event_time,
        kind: 'finding',
        id: f.finding_id,
        main: controlLabel(f.control),
        sub: `${f.ref_id} ・ あるべき額 ${formatAmount(f.expected)} ・ 実際 ${formatAmount(f.actual)}`,
        amount: f.delta,
      }),
    ),
  ];
  return lines.sort((a, b2) => b2.t.localeCompare(a.t) || a.kind.localeCompare(b2.kind));
}

const KIND_LABEL = { usage: '利用', recharge: 'チャージ', finding: '検査結果' } as const;

function BillBody({ token }: { token: string }) {
  const api = useApi();
  const { me } = useSession();
  const full = seesFullBill(me);
  // partner / retail は、自分の経路のチャージの状況だけ。利用の履歴と位置は取りに行かない。
  const state = useAsync((s) => (full ? api.bill(token, s) : api.recharges(token, s)), [token, full]);
  const lines = useMemo(() => (state.data ? timeline(state.data) : []), [state.data]);

  return (
    <Async state={state}>
      {(b) => (
        <div className="split">
          <div className="split-main">
            <section className="block" aria-labelledby="h-sub">
              <h2 id="h-sub" className="mono">
                {b.sub_token}
              </h2>
              <p className="dim">
                {b.circle ?? (/CIRCLE\d{2}/.exec(b.sub_token)?.[0] ?? 'サークル不明')}
                {b.period && (
                  <span className="num">
                    {' '}
                    ・ {formatTime(b.period.from)} 〜 {formatTime(b.period.to)} UTC
                  </span>
                )}
              </p>
              {b.recharges_only && <p className="dim small">この役割では、担当の経路のチャージの状況だけを表示します。利用の履歴と位置は表示しません。</p>}
              {canUnmask(me) && <Unmask token={b.sub_token} />}
            </section>
            {b.totals && (
              <section className="block lead" aria-labelledby="h-totals">
                <h2 id="h-totals">期間の合計</h2>
                <dl className="figures">
                  <div>
                    <dt>課金({formatCount(b.totals.usage_records)} 件)</dt>
                    <dd className="num">{formatAmount(b.totals.charged_amount)}</dd>
                  </div>
                  <div>
                    <dt>チャージ({formatCount(b.totals.recharge_count)} 回)</dt>
                    <dd className="num">{formatAmount(b.totals.recharged_amount)}</dd>
                  </div>
                  <div>
                    <dt>取りすぎ(検査結果)</dt>
                    <dd className="num">{b.totals.overcharged ? <span className="over">{formatAmount(b.totals.overcharged)}</span> : <span className="faint">—</span>}</dd>
                  </div>
                  <div>
                    <dt>取り漏れ(検査結果)</dt>
                    <dd className="num">{b.totals.undercharged ? <span className="under">{formatAmount(b.totals.undercharged)}</span> : <span className="faint">—</span>}</dd>
                  </div>
                </dl>
                {b.usage_summary.length > 0 && (
                  <table className="rows">
                    <thead>
                      <tr>
                        <th scope="col">サービス</th>
                        <th scope="col">課金区分</th>
                        <th scope="col">タリフ</th>
                        <th scope="col" className="r">件数</th>
                        <th scope="col" className="r">量</th>
                        <th scope="col" className="r">未課金</th>
                        <th scope="col" className="r">金額</th>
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
                          <td className="r num">{g.unrated ? formatCount(g.unrated) : <span className="faint">—</span>}</td>
                          <td className="r num">{formatAmount(g.amount)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>
            )}
            <section className="block" aria-labelledby="h-tl">
              <h2 id="h-tl">{b.recharges_only ? 'チャージ' : '利用・チャージ・検査結果'}</h2>
              {b.usage_truncated && <p className="dim small">利用記録は新しい {formatCount(b.usage.length)} 件までを表示しています。合計は上の表が全件です。</p>}
              {lines.length === 0 ? (
                <p className="state dim">この加入者の記録はありません。</p>
              ) : (
                <table className="rows timeline">
                  <thead>
                    <tr>
                      <th scope="col">時刻(UTC)</th>
                      <th scope="col">種類</th>
                      <th scope="col">内容</th>
                      <th scope="col">記録</th>
                      <th scope="col" className="r">金額</th>
                    </tr>
                  </thead>
                  <tbody>
                    {lines.map((l) => (
                      <tr key={l.kind + l.id} className={`k-${l.kind}`}>
                        <td className="num">{formatTime(l.t)}</td>
                        <td>{KIND_LABEL[l.kind]}</td>
                        <td>
                          {l.main}
                          <div className="dim small">{l.sub}</div>
                        </td>
                        <td className="mono dim small">{l.id}</td>
                        <td className="r num">
                          {l.kind === 'finding' ? (
                            <span className={l.amount && l.amount > 0 ? 'over' : l.amount && l.amount < 0 ? 'under' : ''}>
                              {formatSignedAmount(l.amount)}
                            </span>
                          ) : l.kind === 'recharge' ? (
                            formatSignedAmount(l.amount)
                          ) : l.amount === null ? (
                            <span className="dim">未課金</span>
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
          </div>
          <aside className="split-side">
            {!b.recharges_only && <Explain token={b.sub_token} />}
            {!b.recharges_only && hasRole(me, 'care_agent', 'ra_analyst', 'fraud_investigator') && <SingleCredit bill={b} />}
            <p className="small">
              <a href={`#/copilot?sub=${encodeURIComponent(b.sub_token)}`}>この加入者について Copilot に尋ねる</a>
            </p>
          </aside>
        </div>
      )}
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
    <section className="block" aria-labelledby="h-explain">
      <h2 id="h-explain">説明</h2>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault();
          void explain.run();
        }}
      >
        <label>
          お客様の申し出(任意)
          <textarea rows={2} maxLength={500} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="例: 昨日 ₹199 が 2 回引かれた" />
        </label>
        <button type="submit" className="btn primary" disabled={explain.busy}>
          {explain.busy ? '記録を調べています' : '説明する'}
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
function Unmask({ token }: { token: string }) {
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
        <p>
          <span className="dim">解除した値: </span>
          <span className="mono clear-value">{clear}</span>
        </p>
        <p className="dim small">
          あと {left} 秒で消えます。この解除は監査記録に残りました。
          <button type="button" className="btn quiet" onClick={() => setClear(null)}>
            いま隠す
          </button>
        </p>
      </div>
    );
  }
  if (!open)
    return (
      <button type="button" className="btn quiet" onClick={() => setOpen(true)}>
        番号を解除して見る
      </button>
    );
  return (
    <form
      className="form unmask"
      onSubmit={(e) => {
        e.preventDefault();
        void unmask.run();
      }}
    >
      <label>
        解除の理由(必須、10 文字以上)
        <input required minLength={10} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
      </label>
      <p className="dim small">解除は毎回、あなたの名前・理由・時刻とともに監査記録に残ります。値は 30 秒だけ表示し、保存しません。</p>
      <InlineError error={unmask.error} />
      <div className="actions">
        <button type="submit" className="btn" disabled={unmask.busy}>
          解除する
        </button>
        <button type="button" className="btn quiet" onClick={() => setOpen(false)}>
          やめる
        </button>
      </div>
    </form>
  );
}

function SingleCredit({ bill }: { bill: Bill }) {
  const token = bill.sub_token;
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [doneId, setDoneId] = useState<string | null>(null);
  const submit = useAction(async () => {
    const a = await api.propose({
      kind: 'credit',
      scope: 'single',
      sub_token: token,
      amount: Number(amount),
      amount_mode: 'fixed',
      reason: reason.trim(),
      rollback_plan: '問題があれば、OCS の取り消しで同じ額を戻す。',
      // 根拠は、この加入者の検査結果。無ければ、見ている請求そのもの。
      evidence: bill.findings.length
        ? bill.findings.slice(0, 20).map((f) => ({ type: 'finding', ref: f.finding_id, note: f.control }))
        : [{ type: 'subscriber_bill', ref: token }],
    });
    setDoneId(a.adjustment_id);
    setOpen(false);
  });

  return (
    <section className="block" aria-labelledby="h-credit">
      <h2 id="h-credit">補償</h2>
      {doneId && (
        <p role="status">
          提案を出しました。承認されるまで残高は変わりません。 <a href={`#/approvals?id=${encodeURIComponent(doneId)}`}>承認待ちで見る</a>
        </p>
      )}
      {!open ? (
        <button type="button" className="btn" onClick={() => setOpen(true)}>
          単発の補償を提案
        </button>
      ) : (
        <form
          className="form"
          onSubmit={(e) => {
            e.preventDefault();
            void submit.run();
          }}
        >
          <label>
            金額(₹)
            <input type="number" min="0.01" max="100000" step="0.01" required value={amount} onChange={(e) => setAmount(e.target.value)} />
          </label>
          <label>
            理由
            <textarea required rows={2} minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <p className="dim small">運用の承認者が承認するまで実行されません。あなた自身は承認できません。</p>
          <InlineError error={submit.error} />
          <div className="actions">
            <button type="submit" className="btn primary" disabled={submit.busy}>
              提案を出す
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
