// Copilot の是正の下書き。外から来た文(苦情など)を読んだ後の提案は、モデルの判断だけでは出さず、
// 人が中身を確かめて出す(console/WORKFLOWS.md の D3・B3)。
import { createContext, useContext, useState } from 'react';
import type { AdjustmentProposal, BillCredit, ProposalDraft } from '../api/types';
import { useAction, useApi } from '../lib/app';
import { formatAmount, kindLabel } from '../lib/format';
import { InlineError } from './bits';

/** 下書きの対象を一文で(承認の画面の target と同じ言い方)。 */
function target(d: ProposalDraft): string {
  if (d.kind === 'tariff_rollback') return `${d.tariff_id ?? '—'} → ${d.to_version ?? '—'}`;
  if (d.kind === 'settlement_hold') return `${d.partner_id ?? '—'} · usage ${d.usage_date ?? '—'}`;
  const each = d.amount_mode === 'overcharged' ? 'refund each overcharge' : d.amount !== null ? `${formatAmount(d.amount)} each` : '—';
  return d.sub_token ? `${d.sub_token} · ${each}` : each;
}

/** 提案の入力に直す。値の無い項目は送らない(サーバーは知らない項目を断る)。 */
function toProposal(d: ProposalDraft, reason: string, plan: string, separate: boolean): AdjustmentProposal {
  const p: AdjustmentProposal = { kind: d.kind, scope: d.scope, reason, rollback_plan: plan, evidence: d.evidence };
  if (separate) p.separate = true;
  if (d.sub_token) p.sub_token = d.sub_token;
  if (d.incident_id) p.incident_id = d.incident_id;
  if (d.kind === 'credit') p.amount_mode = d.amount_mode;
  if (d.amount !== null && d.amount_mode === 'fixed') p.amount = d.amount;
  if (d.tariff_id) p.tariff_id = d.tariff_id;
  if (d.to_version) p.to_version = d.to_version;
  if (d.partner_id) p.partner_id = d.partner_id;
  if (d.usage_date) p.usage_date = d.usage_date;
  return p;
}

/** この加入者をすでに覆っている一括の補償(請求の画面が渡す)。単発の下書きを二重に出させないため。 */
export const CoveringCredits = createContext<BillCredit[]>([]);

export function Drafts({ drafts }: { drafts: ProposalDraft[] }) {
  if (!drafts.length) return null;
  return (
    <ul className="drafts">
      {drafts.map((d, i) => (
        <Draft key={i} d={d} />
      ))}
    </ul>
  );
}

function Draft({ d }: { d: ProposalDraft }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState(d.reason);
  const [plan, setPlan] = useState(d.rollback_plan);
  const [doneId, setDoneId] = useState<string | null>(null);
  const [separate, setSeparate] = useState(false);
  const all = useContext(CoveringCredits);
  const covering = d.kind === 'credit' && d.scope === 'single' ? all : [];
  const submit = useAction(async () => {
    const a = await api.propose(toProposal(d, reason.trim(), plan.trim(), separate));
    setDoneId(a.adjustment_id);
    setOpen(false);
  });

  return (
    <li className="draft">
      <p>
        <span className="tag ai">Draft</span> <strong>{kindLabel(d.kind)}</strong> <span className="tag">{d.scope === 'bulk' ? 'Bulk' : 'Single'}</span>{' '}
        <span className="mono">{target(d)}</span>
      </p>
      {doneId ? (
        <p className="small">
          <span className="tag active">Proposed</span> <a href={`#/approvals?id=${encodeURIComponent(doneId)}`}>Open in approvals</a>
        </p>
      ) : !open ? (
        <p className="actions">
          {covering.length > 0 && <span className="tag warn">Already covered by a bulk credit</span>}
          {/* 覆われているときは、次の一手ではない */}
          <button type="button" className={`btn${covering.length ? ' quiet' : ' primary'}`} onClick={() => setOpen(true)}>
            Review and propose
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
          {d.evidence.length > 0 && (
            <ul className="evidence">
              {d.evidence.map((e, i) => (
                <li key={i}>
                  {e.note ?? e.type} <span className="mono dim small">{e.ref}</span>
                </li>
              ))}
            </ul>
          )}
          {covering.length > 0 && <CoveredNotice covering={covering} separate={separate} setSeparate={setSeparate} />}
          <label>
            Reason
            <textarea required rows={2} minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <label>
            Rollback plan
            <textarea required rows={2} minLength={10} maxLength={1000} value={plan} onChange={(e) => setPlan(e.target.value)} />
          </label>
          <InlineError error={submit.error} />
          <div className="actions">
            <button type="submit" className="btn primary" disabled={submit.busy || (covering.length > 0 && !separate)}>
              Submit for approval
            </button>
            <button type="button" className="btn quiet" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </li>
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
