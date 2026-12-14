// copilot の会話。インシデントか加入者の案件に結び付く。
// energy を出すのは「考えている間の入力欄の縁」だけ。答えが出たら引く。
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, messageFor } from '../api/client';
import type { CopilotReply } from '../api/types';
import { useApi } from '../lib/app';
import { Answer, Degraded } from './bits';

type Turn = { role: 'user'; content: string } | { role: 'assistant'; reply: CopilotReply } | { role: 'error'; error: unknown };

export function CopilotPanel({
  scopeType,
  scopeId,
  suggestions = [],
  compact = false,
}: {
  scopeType: 'incident' | 'subscriber';
  scopeId: string;
  suggestions?: string[];
  compact?: boolean;
}) {
  const api = useApi();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState('');
  const [thinking, setThinking] = useState(false);
  // AI が動いている間だけ、画面の下端にも energy を出す(Shell の .energy-edge が body のクラスを見る)。
  useEffect(() => {
    document.body.classList.toggle('ai-working', thinking);
    return () => document.body.classList.remove('ai-working');
  }, [thinking]);
  const [receding, setReceding] = useState(false);
  const sessionId = useRef<string | null>(null);
  const [llmDown, setLlmDown] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);
  const scopeRef = useRef('');
  scopeRef.current = `${scopeType}:${scopeId}`;

  // 案件が変われば会話も変える(記憶は案件ごと)。
  useEffect(() => {
    sessionId.current = null;
    setTurns([]);
    setThinking(false);
    setLlmDown(false);
  }, [scopeType, scopeId]);

  useEffect(() => {
    const el = logRef.current;
    if (el && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight });
  }, [turns, thinking]);

  async function send(content: string) {
    const q = content.trim();
    if (!q || thinking) return;
    setText('');
    setTurns((t) => [...t, { role: 'user', content: q }]);
    setThinking(true);
    const scope = `${scopeType}:${scopeId}`;
    try {
      if (!sessionId.current) {
        const sess = await api.openCopilot(scopeType, scopeId);
        sessionId.current = sess.session_id;
        setLlmDown(!sess.llm_available);
      }
      const reply = await api.sendCopilot(sessionId.current, q);
      if (scope !== scopeRef.current) return; // 待つ間に案件が変わった
      setTurns((t) => [...t, { role: 'assistant', reply }]);
    } catch (error) {
      if (error instanceof ApiError && error.kind === 'not_found') sessionId.current = null;
      if (scope === scopeRef.current) setTurns((t) => [...t, { role: 'error', error }]);
    } finally {
      setThinking(false);
      setReceding(true);
      setTimeout(() => setReceding(false), 900);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void send(text);
  }

  const degraded = llmDown || turns.some((t) => t.role === 'assistant' && t.reply.degraded);

  return (
    <section className={`copilot${compact ? ' compact' : ''}`} aria-label="Copilot">
      {degraded && <Degraded />}
      <div className="copilot-log" ref={logRef} aria-live="polite">
        {turns.length === 0 && !thinking && (
          <div className="copilot-empty">
            <p className="dim">この案件について尋ねられます。答えには根拠の引用が付きます。</p>
            {suggestions.map((s) => (
              <button type="button" key={s} className="suggest" onClick={() => void send(s)}>
                {s}
              </button>
            ))}
          </div>
        )}
        {turns.map((t, i) =>
          t.role === 'user' ? (
            <p key={i} className="turn user">
              {t.content}
            </p>
          ) : t.role === 'error' ? (
            <p key={i} className="turn inline-error" role="alert">
              {messageFor(t.error)}
            </p>
          ) : (
            <Answer key={i} reply={t.reply} />
          ),
        )}
        {thinking && (
          <p className="turn thinking-note" role="status">
            記録を調べています
          </p>
        )}
      </div>
      <form onSubmit={onSubmit} className={`ask${thinking ? ' thinking' : ''}${receding ? ' receding' : ''}`}>
        <div className="ask-inner">
        <label className="sr-only" htmlFor={`ask-${scopeId}`}>
          Copilot への質問
        </label>
        <textarea
          id={`ask-${scopeId}`}
          rows={compact ? 1 : 2}
          value={text}
          placeholder={compact ? '質問を書く' : '質問を書く(Enter で送信、Shift+Enter で改行)'}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send(text);
            }
          }}
        />
        <button type="submit" className="btn primary" disabled={thinking || !text.trim()}>
          {thinking ? '考え中' : '送信'}
        </button>
        </div>
      </form>
    </section>
  );
}
