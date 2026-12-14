// 小さなコンポーネント。色は役割を示す所にだけ使う(取りすぎ=暖色、取り漏れ=寒色、原因の4分類)。
import { useId, useState, type ReactNode } from 'react';
import { ApiError, messageFor } from '../api/client';
import type { Citation, CopilotReply, DimPair } from '../api/types';
import { causeLabel, columnLabel, formatAmount, kindLabel } from '../lib/format';
import type { AsyncState } from '../lib/app';

export function Loading({ label = '読み込んでいます' }: { label?: string }) {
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
      {forbidden ? (
        <p className="dim">この内容を見る役割が付いていません。必要な場合は管理者に依頼してください。この操作は記録されます。</p>
      ) : (
        onRetry && (
          <button type="button" className="btn" onClick={onRetry}>
            やり直す
          </button>
        )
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
          最新の内容を読めませんでした({messageFor(state.error)})。前に読んだ内容を表示しています。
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

/** 金額。over は加入者に返す金額(暖色)、under は失った収益(寒色)。0 は薄く出す。 */
export function Amount({ value, side, estimated }: { value: number; side: 'over' | 'under'; estimated?: boolean }) {
  const zero = !value;
  return (
    <span className={`num ${zero ? 'faint' : side}`}>
      {zero ? '—' : formatAmount(Math.abs(value))}
      {!zero && estimated && <Est />}
    </span>
  );
}

export const Est = () => <span className="tag est">推定</span>;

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
  tariff_clause: 'タリフ文書の条項',
  tariff_change: '料金の変更',
  usage_record: '利用記録',
  usage: '利用記録',
  tariff: 'タリフ',
  fraud_note: '不正調査のメモ',
  traffic: '利用の集計',
  usage_summary: '利用の集計',
  traffic_aggregate: '利用の集計',
  recharge: 'チャージ',
  finding: '検査結果',
  alarm: 'アラーム',
  complaint: '苦情',
  incident: 'インシデント',
  adjustment: '是正の提案',
  document: '文書',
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
  if (!items.length) return <p className="dim small">根拠の引用はありません。</p>;
  const cur = open !== null ? items[open] : undefined;
  return (
    <div className="cites">
      <ul className="chips" aria-label="根拠">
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
            <dt>種類</dt>
            <dd>{CITE_KIND[cur.kind] ?? cur.kind}</dd>
            <dt>内容</dt>
            <dd>{cur.label}</dd>
            {cur.source_ref && (
              <>
                <dt>出典</dt>
                <dd className="mono">{cur.source_ref}</dd>
              </>
            )}
            {cur.ref_id && (
              <>
                <dt>記録</dt>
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
  no_api_key: '言語モデルの鍵が設定されていません',
  citation_validation_failed: '言語モデルの答えの引用が記録と合いませんでした',
  too_many_rounds: '言語モデルが決められた回数で答えを出せませんでした',
  too_many_tool_calls: '言語モデルが道具を呼びすぎました',
  max_tokens: '言語モデルの答えが長さの上限に達しました',
  deadline: '言語モデルが時間内に答えませんでした',
  timeout: '言語モデルが時間内に答えませんでした',
  connection: '言語モデルにつながりませんでした',
  llm_unavailable: '言語モデルにつながっていません',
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
          {tc.status !== 'ok' && ` — ${tc.status === 'denied' ? '権限がなく使えなかった' : tc.status === 'invalid_input' ? '入力が正しくなく使えなかった' : '失敗'}`}
        </p>
      ))}
      {reply.degraded && (
        <p className="answer-flag">
          <span className="tag">縮退モードの答え</span>
          <span className="dim small">
            {DEGRADED_REASON[reply.degraded_reason ?? ''] ?? '言語モデルを使えませんでした'}。記録から機械的に組み立てた内容です。
          </span>
        </p>
      )}
      {reply.blocked && (
        <p className="answer-flag">
          <span className="tag">出力を止めました</span>
          <span className="dim small">答えにマスクされていない値らしいものがあったため、表示していません。監査記録に残りました。</span>
        </p>
      )}
      {reply.abstained && (
        <p className="answer-flag">
          <span className="tag">答えを控えました</span>
          <span className="dim small">根拠が足りないか、この役割では答えられない内容です。</span>
        </p>
      )}
      <p className="answer">
        {splitAnswer(reply.content, reply.blocked ? [] : reply.citations).map((part, i) =>
          typeof part === 'number' ? (
            <sup key={i} className="cite-ref" aria-label={`根拠 ${part}`}>
              {part}
            </sup>
          ) : (
            part
          ),
        )}
      </p>
      {reply.proposals.map((p, i) => (
        <p key={i} className="small">
          是正の提案を出しました({kindLabel(p.kind) || '是正'})。承認されるまで何も実行されません。{' '}
          {p.adjustment_id && <a href={`#/approvals?id=${encodeURIComponent(p.adjustment_id)}`}>承認待ちで見る</a>}
        </p>
      ))}
      {reply.proposal_drafts.length > 0 && (
        <p className="small dim">
          是正の下書きが {reply.proposal_drafts.length} 件あります。外から来た文(苦情など)を読んだ後のため、提案にはしていません。内容を確かめて、人の手で提案してください。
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
      <span className="tag">縮退モード</span>
      {children ?? '言語モデルに届いていません。検査・アラーム・インシデントは動き続けています。下の内容は記録から機械的に組み立てたものです。'}
    </p>
  );
}

export function PageHead({ title, sub, right }: { title: string; sub?: ReactNode; right?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p className="dim">{sub}</p>}
      </div>
      {right && <div className="page-head-right">{right}</div>}
    </header>
  );
}
