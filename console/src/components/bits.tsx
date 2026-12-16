// 小さなコンポーネント。画面の文は英語。補足の説明文は置かず、見た目と並びで分かるようにする(DESIGN.md)。
import { useId, useState, type ReactNode } from 'react';
import Markdown from 'react-markdown';
import remarkBreaks from 'remark-breaks';
import remarkGfm from 'remark-gfm';
import { ApiError, messageFor } from '../api/client';
import type { Citation, CopilotAgent, CopilotReply, DimPair } from '../api/types';
import { adjustmentTargetParts, causeLabel, columnLabel, formatAmount } from '../lib/format';
import { href, useSession, type AsyncState } from '../lib/app';
import { tariffDocHref } from '../lib/links';

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <p className="state" role="status" aria-live="polite">
      <span className="dots" aria-hidden="true" />
      {label}
    </p>
  );
}

export function ErrorState({ error, onRetry, hint }: { error: unknown; onRetry?: () => void; hint?: ReactNode }) {
  const forbidden = error instanceof ApiError && error.kind === 'forbidden';
  return (
    <div className={`state failed${forbidden ? ' denied' : ''}`} role="alert">
      <p className="state-title">{messageFor(error)}</p>
      {forbidden && hint && <p>{hint}</p>}
      {!forbidden && onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Retry
        </button>
      )}
      {error instanceof ApiError && error.traceId && <p className="mono trace-id">trace {error.traceId}</p>}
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
  errorHint,
  children,
}: {
  state: AsyncState<T>;
  empty?: ReactNode;
  /** 拒否されたときに添える事実と次の一手(例: 担当外の circle と、回す先)。 */
  errorHint?: ReactNode;
  isEmpty?: (d: T) => boolean;
  children: (d: T) => ReactNode;
}) {
  if (state.data === undefined) {
    if (state.loading) return <Loading />;
    return <ErrorState error={state.error} onRetry={state.reload} hint={errorHint} />;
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
export function Amount({ value, side, estimated }: { value: number; side: 'over' | 'under'; estimated?: boolean }) {
  const zero = !value;
  return (
    <span className={`num ${zero ? 'faint' : side}`}>
      {zero ? '—' : formatAmount(Math.abs(value))}
      {!zero && estimated && <Est />}
    </span>
  );
}

export const Est = () => <span className="tag est">est.</span>;

export function SigChips({ pairs }: { pairs: DimPair[] }) {
  return (
    <span className="chips">
      {pairs.map((p) => (
        <span className="chip" key={p.column + p.value} title={`${columnLabel(p.column)} ${p.value}`}>
          <span className="chip-k">{columnLabel(p.column)}</span>
          <span className="mono chip-v">{p.value}</span>
        </span>
      ))}
    </span>
  );
}

export function CauseMark({ cause }: { cause: string }) {
  return (
    <span className="cause">{causeLabel(cause)}</span>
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

/** 引用を本文に出た順に並べ替える(読む順と番号をそろえる)。本文に出ない引用は後ろに。 */
export function orderCitations(text: string, citations: Citation[]): Citation[] {
  const order = [...text.matchAll(/\[cite:([^\]\s]+)\]/g)].map((m) => m[1]);
  const pos = (c: Citation) => {
    const i = order.indexOf(c.id);
    return i < 0 ? Number.MAX_SAFE_INTEGER : i;
  };
  return [...citations].sort((a, b) => pos(a) - pos(b));
}

/** 同じものを指す引用(同じ記録・同じ条項)は1つにまとめる。答えの番号もこの並びに合わせる。 */
export function uniqueCitations(citations: Citation[]): Citation[] {
  const seen = new Set<string>();
  return citations.filter((c) => {
    const k = `${c.kind}:${citeChipLabel(c)}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/** 根拠の引用。押すと種類・出典(文書とページ・条項)・記録の ID が開く。 */
export function Citations({ items: all }: { items: Citation[] }) {
  const items = uniqueCitations(all);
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
                <dd className="mono">
                  {cur.doc_id && tariffDocHref(cur.doc_id) ? <a href={tariffDocHref(cur.doc_id)!}>{cur.source_ref}</a> : cur.source_ref}
                </dd>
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
  const shown = uniqueCitations(citations);
  const key = (c: Citation) => `${c.kind}:${citeChipLabel(c)}`;
  let last = 0;
  for (const m of text.matchAll(/\s*\[cite:([^\]\s]+)\]/g)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const c = citations.find((x) => x.id === m[1]);
    const i = c ? shown.findIndex((x) => key(x) === key(c)) : -1;
    // 同じ引用が続けて並ぶときは、番号を1つだけ
    if (i >= 0 && out[out.length - 1] !== i + 1) out.push(i + 1);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** 引用の番号を、Markdown の中ではリンク(#cite-N)の形で持たせる。描くときに上付きの番号に戻す。 */
export function answerMarkdown(text: string, citations: Citation[]): string {
  return splitAnswer(text, citations)
    .map((part) => (typeof part === 'number' ? `[${part}](#cite-${part})` : part))
    .join('');
}

/**
 * 答えの文(モデルは Markdown で書く: 太字、箇条書き、表など)。
 * 生の HTML は描かない(react-markdown の既定)。外へのリンクと画像は描かず文字だけにする:
 * 答えは苦情や料金表の文を読んで書くので、仕込まれたリンクや画像の読み込みを画面から踏ませない。
 */
export function AnswerText({ text, citations }: { text: string; citations: Citation[] }) {
  return (
    <div className="answer">
      <Markdown
        remarkPlugins={[remarkGfm, remarkBreaks]}
        disallowedElements={['img']}
        unwrapDisallowed
        components={{
          a: ({ href: to, children }) => {
            const n = /^#cite-(\d+)$/.exec(to ?? '')?.[1];
            return n ? (
              <sup className="cite-ref" aria-label={`Source ${n}`}>
                {n}
              </sup>
            ) : (
              <>{children}</>
            );
          },
        }}
      >
        {answerMarkdown(text, citations)}
      </Markdown>
    </div>
  );
}

/** Copilot が見たもの(道具)を、業務の言葉で。知らない名前は語に分けて出す。 */
const TOOL_LABEL: Record<string, string> = {
  get_usage_summary: 'Usage',
  get_subscriber_usage: 'Usage',
  get_recharge_history: 'Recharges',
  lookup_tariff: 'Tariff',
  get_tariff_changes: 'Tariff changes',
  get_incident_status: 'Incident',
  get_traffic_aggregate: 'Traffic',
  get_degree_tables: 'Deviations',
  search_documents: 'Documents',
  propose_adjustment: 'Draft',
};
const toolLabel = (n: string) =>
  TOOL_LABEL[n] ?? n.replace(/^(get|lookup|search|list)_/, '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

/** copilot の答え1回分。請求の説明と会話で同じ見せ方にする。 */
export function Answer({ reply }: { reply: CopilotReply }) {
  const { me } = useSession();
  // trace の番号は、それで調べる役割(運用と監査)にだけ出す
  const seesTrace = me.roles.some((r) => r === 'ra_analyst' || r === 'security_admin');
  const cites = reply.blocked ? [] : orderCitations(reply.content, reply.citations);
  return (
    <div className="turn assistant">
      {reply.tool_calls.length > 0 && (
        <p className="tool-note">
          Checked{' '}
          {reply.tool_calls.map((tc, j) => (
            <span key={j} className={tc.status === 'ok' ? undefined : tc.status === 'denied' ? 'bad' : 'warn-text'}>
              {j > 0 && ' · '}
              {toolLabel(tc.name)}
              {tc.status !== 'ok' && ` (${tc.status === 'denied' ? 'denied' : tc.status === 'invalid_input' ? 'invalid input' : 'failed'})`}
            </span>
          ))}
        </p>
      )}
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
      <AnswerText text={reply.content} citations={cites} />
      {!reply.blocked && <Citations items={cites} />}
      <AnswerMeta reply={reply} seesTrace={seesTrace} />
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

/** 是正の対象。加入者のトークンはほかの画面と同じ等幅で。 */
export function Target({ a, linkSub = false }: { a: { kind: string; scope: string; params: Record<string, unknown> }; linkSub?: boolean }) {
  const { token, text } = adjustmentTargetParts(a);
  return token ? (
    <>
      {/* 請求を見られる役割には、加入者の請求へのリンク */}
      {linkSub ? (
        <a className="mono" href={href('bill', token)}>
          {token}
        </a>
      ) : (
        <span className="mono">{token}</span>
      )}{' '}
      · {text}
    </>
  ) : (
    <>{text}</>
  );
}

const AGENT_LABEL: Record<CopilotAgent, string> = { billing_inquiry: 'Billing inquiry agent', revenue_assurance: 'Revenue assurance agent' };

/** どの担当が答えたか。モデル・答え直し・trace は、それで調べる役割(分析とセキュリティ管理)にだけ出す。 */
function AnswerMeta({ reply, seesTrace }: { reply: CopilotReply; seesTrace: boolean }) {
  return (
    <>
      {reply.agent && (
        <p className="answer-meta small dim">
          <span>{AGENT_LABEL[reply.agent]}</span>
          {seesTrace && reply.model && <span className="mono">{reply.model}</span>}
          {seesTrace && reply.escalated && <span>re-answered by the stronger model</span>}
        </p>
      )}
      {seesTrace && reply.trace_id && <p className="mono trace-id">trace {reply.trace_id}</p>}
    </>
  );
}
