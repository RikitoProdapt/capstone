// 小さなコンポーネント。画面の文は英語。補足の説明文は置かず、見た目と並びで分かるようにする(DESIGN.md)。
import { useId, useState, type ReactNode } from 'react';
import { ApiError, messageFor } from '../api/client';
import type { Citation, CopilotReply, DimPair } from '../api/types';
import { causeLabel, columnLabel, formatAmount, formatAmountWhole, kindLabel } from '../lib/format';
import type { AsyncState } from '../lib/app';

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <p className="state" role="status" aria-live="polite">
      <span className="dots" aria-hidden="true" />
      {label}
    </p>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const forbidden = error instanceof ApiError && error.kind === 'forbidden';
  return (
    <div className="state" role="alert">
      <p className="state-title">{messageFor(error)}</p>
      {!forbidden && onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Retry
        </button>
      )}
      {error instanceof ApiError && error.traceId && <p className="dim mono small">trace {error.traceId}</p>}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="state dim">{children}</p>;
}

/** 読み込み中・失敗・空・内容あり、を1か所で出し分ける。 */
export function Async<T>({
  state,
  empty,
  isEmpty,
  children,
}: {
  state: AsyncState<T>;
  empty?: ReactNode;
  isEmpty?: (d: T) => boolean;
  children: (d: T) => ReactNode;
}) {
  if (state.data === undefined) {
    if (state.loading) return <Loading />;
    return <ErrorState error={state.error} onRetry={state.reload} />;
  }
  return (
    <>
      {state.error !== null && state.error !== undefined && (
        <p className="stale" role="status">
          Showing earlier data · {messageFor(state.error)}
        </p>
      )}
      {isEmpty?.(state.data) ? <Empty>{empty}</Empty> : children(state.data)}
    </>
  );
}

export function InlineError({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="inline-error" role="alert">
      {messageFor(error)}
    </p>
  );
}

/** 金額。over は取りすぎ(加入者に返す)、under は取り漏れ(失った収益)。系列の色で分ける。0 は「—」。 */
export function Amount({ value, side, estimated, whole }: { value: number; side: 'over' | 'under'; estimated?: boolean; whole?: boolean }) {
  const zero = !value;
  return (
    <span className={`num ${zero ? 'faint' : side}`} title={zero || !whole ? undefined : formatAmount(Math.abs(value))}>
      {zero ? '—' : whole ? formatAmountWhole(Math.abs(value)) : formatAmount(Math.abs(value))}
      {!zero && estimated && <Est />}
    </span>
  );
}

export const Est = () => <span className="tag est">est.</span>;

export function SigChips({ pairs }: { pairs: DimPair[] }) {
  return (
    <span className="chips">
      {pairs.map((p) => (
        <span className="chip" key={p.column + p.value}>
          <span className="chip-k">{columnLabel(p.column)}</span>
          <span className="mono">{p.value}</span>
        </span>
      ))}
    </span>
  );
}

export function CauseMark({ cause }: { cause: string }) {
  return (
    <span className="cause">
      <span className={`cause-dot c-${cause}`} aria-hidden="true" />
      {causeLabel(cause)}
    </span>
  );
}

const CITE_KIND: Record<string, string> = {
  tariff_clause: 'Tariff clause',
  tariff_change: 'Tariff change',
  usage_record: 'Usage record',
  usage: 'Usage record',
  tariff: 'Tariff',
  fraud_note: 'Fraud note',
  traffic: 'Usage summary',
  usage_summary: 'Usage summary',
  traffic_aggregate: 'Usage summary',
  recharge: 'Recharge',
  finding: 'Finding',
  alarm: 'Alarm',
  complaint: 'Complaint',
  incident: 'Incident',
  adjustment: 'Adjustment',
  document: 'Document',
};
const DOC_KINDS = new Set(['tariff_clause', 'tariff_change', 'complaint', 'document']);

/** チップに出す短い見出し。文書は出典(文書名とページ・条項)、記録は ID。 */
export function citeChipLabel(c: Citation): string {
  if (DOC_KINDS.has(c.kind)) return c.source_ref ?? c.label;
  return c.ref_id ?? c.label;
}

/** 根拠の引用。押すと種類・出典(文書とページ・条項)・記録の ID が開く。 */
export function Citations({ items }: { items: Citation[] }) {
  const [open, setOpen] = useState<number | null>(null);
  const panelId = useId();
  if (!items.length) return null;
  const cur = open !== null ? items[open] : undefined;
  return (
    <div className="cites">
      <ul className="chips" aria-label="Sources">
        {items.map((c, i) => (
          <li key={c.id || i}>
            <button
              type="button"
              className={`chip chip-btn${open === i ? ' on' : ''}`}
              aria-expanded={open === i}
              aria-controls={panelId}
              onClick={() => setOpen(open === i ? null : i)}
            >
              <span className="chip-k">{i + 1}</span>
              <span className="mono">{citeChipLabel(c)}</span>
            </button>
          </li>
        ))}
      </ul>
      <div id={panelId}>
        {cur && (
          <dl className="cite-detail">
            <dt>Type</dt>
            <dd>{CITE_KIND[cur.kind] ?? cur.kind}</dd>
            <dt>Says</dt>
            <dd>{cur.label}</dd>
            {cur.source_ref && (
              <>
                <dt>Source</dt>
                <dd className="mono">{cur.source_ref}</dd>
              </>
            )}
            {cur.ref_id && (
              <>
                <dt>Record</dt>
                <dd className="mono">{cur.ref_id}</dd>
              </>
            )}
          </dl>
        )}
      </div>
    </div>
  );
}

const DEGRADED_REASON: Record<string, string> = {
  no_api_key: 'no model key',
  citation_validation_failed: 'citations did not match records',
  too_many_rounds: 'too many rounds',
  too_many_tool_calls: 'too many tool calls',
  max_tokens: 'answer too long',
  deadline: 'model timed out',
  timeout: 'model timed out',
  connection: 'model unreachable',
  llm_unavailable: 'model unreachable',
};

/**
 * 答えの文の [cite:ID] を、下の根拠のチップと同じ番号に置き換える。
 * 対応する引用が無いマーカーは、ID を見せずに落とす(サーバーは対応しない引用のある答えを返さない)。
 */
export function splitAnswer(text: string, citations: Citation[]): (string | number)[] {
  const out: (string | number)[] = [];
  let last = 0;
  for (const m of text.matchAll(/\s*\[cite:([^\]\s]+)\]/g)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const i = citations.findIndex((c) => c.id === m[1]);
    if (i >= 0) out.push(i + 1);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** copilot の答え1回分。請求の説明と会話で同じ見せ方にする。 */
export function Answer({ reply }: { reply: CopilotReply }) {
  return (
    <div className="turn assistant">
      {reply.tool_calls.map((tc, j) => (
        <p key={j} className="tool-note">
          <span className="mono">{tc.name}</span>
          {tc.status !== 'ok' && ` — ${tc.status === 'denied' ? 'denied' : tc.status === 'invalid_input' ? 'invalid input' : 'failed'}`}
        </p>
      ))}
      {reply.degraded && (
        <p className="answer-flag">
          <span className="tag warn">Fallback</span>
          <span className="dim small">{DEGRADED_REASON[reply.degraded_reason ?? ''] ?? 'model unavailable'}</span>
        </p>
      )}
      {reply.blocked && (
        <p className="answer-flag">
          <span className="tag attn">Blocked</span>
          <span className="dim small">unmasked value in answer</span>
        </p>
      )}
      {reply.abstained && (
        <p className="answer-flag">
          <span className="tag">No answer</span>
          <span className="dim small">not enough evidence</span>
        </p>
      )}
      <p className="answer">
        {splitAnswer(reply.content, reply.blocked ? [] : reply.citations).map((part, i) =>
          typeof part === 'number' ? (
            <sup key={i} className="cite-ref" aria-label={`Source ${part}`}>
              {part}
            </sup>
          ) : (
            part
          ),
        )}
      </p>
      {reply.proposals.map((p, i) => (
        <p key={i} className="small">
          <span className="tag">Proposed</span> {kindLabel(p.kind) || 'Adjustment'}{' '}
          {p.adjustment_id && <a href={`#/approvals?id=${encodeURIComponent(p.adjustment_id)}`}>Open in approvals</a>}
        </p>
      ))}
      {reply.proposal_drafts.length > 0 && (
        <p className="small">
          <span className="tag warn">Draft</span> {reply.proposal_drafts.length} adjustment {reply.proposal_drafts.length === 1 ? 'draft' : 'drafts'} — review and propose manually
        </p>
      )}
      {!reply.blocked && <Citations items={reply.citations} />}
      {reply.trace_id && <p className="dim mono small">trace {reply.trace_id}</p>}
    </div>
  );
}

export function Degraded({ children }: { children?: ReactNode }) {
  return (
    <p className="degraded" role="status">
      <span className="tag">Fallback</span>
      {children ?? 'Language model unavailable — answers are built from records'}
    </p>
  );
}

export function PageHead({ title, sub, right }: { title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <div className="page-sub">{sub}</div>}
      </div>
      {right && <div className="page-head-right">{right}</div>}
    </header>
  );
}
