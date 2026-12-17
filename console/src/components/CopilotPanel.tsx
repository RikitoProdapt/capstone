// copilot の会話。Incident detail の横に置き、そのインシデントに結び付く(加入者の案件は Bills の Explain)。
// energy を出すのは「考えている間の入力欄の縁」だけ。答えが出たら引く。
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError } from '../api/client';
import type { CopilotReply } from '../api/types';
import { useApi } from '../lib/app';
import { Answer, Degraded, ErrorState } from './bits';

type Turn = { role: 'user'; content: string } | { role: 'assistant'; reply: CopilotReply } | { role: 'error'; error: unknown };

export function CopilotPanel({ incidentId, suggestions = [] }: { incidentId: string; suggestions?: string[] }) {
  const api = useApi();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState('');
  const [thinking, setThinking] = useState(false);
  // AI が動いている間だけ、画面の下端にも energy を出す(Shell の .energy-edge が body のクラスを見る)。
  // 言語モデルにつながっていない(縮退)ときは出さない(AI が役に立っている時だけ光らせる)
  const [receding, setReceding] = useState(false);
  const sessionId = useRef<string | null>(null);
  const [llmDown, setLlmDown] = useState(false);
  const llmDownRef = useRef(false);
  llmDownRef.current = llmDown;
  useEffect(() => {
    document.body.classList.toggle('ai-working', thinking && !llmDown);
    return () => document.body.classList.remove('ai-working');
  }, [thinking, llmDown]);

  const logRef = useRef<HTMLDivElement>(null);
  const scopeRef = useRef('');
  scopeRef.current = incidentId;

  // 案件が変われば会話も変える(記憶は案件ごと)。
  useEffect(() => {
    sessionId.current = null;
    setTurns([]);
    setThinking(false);
    setLlmDown(false);
  }, [incidentId]);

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
    const scope = incidentId;
    try {
      if (!sessionId.current) {
        const sess = await api.openCopilot('incident', incidentId);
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
    <section className="copilot compact" aria-label="Copilot">
      {degraded && <Degraded />}
      <div className="copilot-log" ref={logRef} aria-live="polite">
        {turns.length === 0 && !thinking && suggestions.length > 0 && (
          <div className="copilot-empty">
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
            // 拒否と失敗は、ほかの画面と同じエラーのまとまり(理由と trace)で
            <div key={i} className="turn">
              <ErrorState error={t.error} />
            </div>
          ) : (
            <Answer key={i} reply={t.reply} />
          ),
        )}
        {thinking && (
          <p className="turn thinking-note" role="status">
            Checking records
          </p>
        )}
      </div>
      <form onSubmit={onSubmit} className={`ask${thinking && !llmDown ? ' thinking' : ''}${receding && !llmDown ? ' receding' : ''}`}>
        <div className="ask-inner">
        <label className="sr-only" htmlFor={`ask-${incidentId}`}>
          Ask Copilot
        </label>
        <textarea
          id={`ask-${incidentId}`}
          rows={1}
          value={text}
          placeholder="Ask about this incident"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send(text);
            }
          }}
        />
        {/* AI の窓の送るボタンは、画面の主の操作にしない */}
        <button type="submit" className="btn" disabled={thinking || !text.trim()}>
          {thinking ? 'Thinking' : 'Send'}
        </button>
        </div>
      </form>
    </section>
  );
}
