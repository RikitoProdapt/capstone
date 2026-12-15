// トレース。1つの trace id の区間を、始まりの順に滝の形で並べる(console/WORKFLOWS.md の O2「どこで遅れているか」)。
import { useEffect, useState, type FormEvent } from 'react';
import { useApi, useAsync } from '../lib/app';
import { formatCount, formatTime } from '../lib/format';
import { Async } from './bits';

export function TraceLookup({ children, preset }: { children?: (traceId: string) => React.ReactNode; preset?: string }) {
  const [input, setInput] = useState('');
  const [traceId, setTraceId] = useState('');
  // 表の行から選ばれた trace は、打ち直さずにそのまま追う
  useEffect(() => {
    if (preset) {
      setInput(preset);
      setTraceId(preset.toLowerCase());
    }
  }, [preset]);
  function submit(e: FormEvent) {
    e.preventDefault();
    setTraceId(input.trim().toLowerCase());
  }
  return (
    <section className="block" aria-labelledby="h-trace">
      <h2 id="h-trace">Trace</h2>
      <form className="lookup-inline" onSubmit={submit} role="search">
        <label htmlFor="trace-id" className="sr-only">
          Trace ID
        </label>
        <input id="trace-id" className="mono" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Trace ID" required pattern="[0-9a-fA-F]{32}" title="32 hex characters" spellCheck={false} />
        <button type="submit" className="btn">
          Trace
        </button>
      </form>
      {traceId && (
        <>
          <Waterfall key={traceId} traceId={traceId} />
          {children?.(traceId)}
        </>
      )}
    </section>
  );
}

function Waterfall({ traceId }: { traceId: string }) {
  const api = useApi();
  const state = useAsync((s) => api.trace(traceId, s), [traceId]);
  return (
    <Async state={state} isEmpty={(t) => t.spans.length === 0 && t.llm_calls.length === 0} empty="No spans for this trace">
      {(t) => {
        const start = Math.min(...t.spans.map((x) => Date.parse(x.started_at)));
        const end = Math.max(...t.spans.map((x) => Date.parse(x.started_at) + (x.duration_ms ?? 0)));
        const total = Math.max(1, end - start);
        // 子を持たない区間のうち、いちばん長いもの
        const parents = new Set(t.spans.map((x) => x.parent).filter(Boolean));
        const byId = new Map(t.spans.map((x) => [x.span_id, x]));
        const depth = (x: (typeof t.spans)[number]): number => {
          let d = 0;
          for (let p = x.parent ? byId.get(x.parent) : undefined; p && d < 8; p = p.parent ? byId.get(p.parent) : undefined) d++;
          return d;
        };
        const slowest = [...t.spans].filter((x) => !parents.has(x.span_id)).sort((a, b) => (b.duration_ms ?? 0) - (a.duration_ms ?? 0))[0]?.span_id;
        return (
          <>
            {t.spans.length > 0 && (
              <table className="rows waterfall">
                <thead>
                  <tr>
                    <th scope="col">Span</th>
                    <th scope="col" className="r">Start</th>
                    <th scope="col" className="r">Duration</th>
                    <th scope="col" className="bar-col">
                      <span className="sr-only">Timeline</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {t.spans.map((x) => {
                    const off = Date.parse(x.started_at) - start;
                    const dur = x.duration_ms ?? 0;
                    // 落ちた区間はエラーの色。いちばん長い葉の区間(遅れの元)は主役の色。ほかは無彩色
                    const failed = Number(x.attrs.status) >= 500 || x.attrs.error !== undefined;
                    const tone = failed ? 'failed' : x.span_id === slowest ? 'slowest' : '';
                    return (
                      <tr key={x.span_id}>
                        <th scope="row" className="mono" style={{ paddingLeft: `${depth(x) * 16}px` }}>
                          {depth(x) > 0 && <span className="faint">└ </span>}
                          {x.name}
                          {tone === 'slowest' && <span className="tag">Slowest step</span>}
                          {tone === 'failed' && <span className="tag attn">Failed</span>}
                        </th>
                        <td className="r num">+{formatCount(off)} ms</td>
                        <td className="r num">{x.duration_ms === null ? '—' : `${formatCount(dur)} ms`}</td>
                        <td className="bar-col">
                          <span className={`lane${tone ? ` ${tone}` : ''}`} aria-hidden="true">
                            <span style={{ left: `${(off / total) * 100}%`, width: `${Math.max(0.5, (dur / total) * 100)}%` }} />
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            {t.llm_calls.length > 0 && (
              <>
                <h3>Language model calls</h3>
                <table className="rows narrow">
                  <thead>
                    <tr>
                      <th scope="col">Time (UTC)</th>
                      <th scope="col">Purpose</th>
                      <th scope="col">Model</th>
                      <th scope="col" className="r">Tokens in / out</th>
                      <th scope="col" className="r">Latency</th>
                      <th scope="col">Result</th>
                    </tr>
                  </thead>
                  <tbody>
                    {t.llm_calls.map((c) => (
                      <tr key={c.call_id}>
                        <td className="num">{formatTime(c.at)}</td>
                        <td>{c.purpose}</td>
                        <td className="mono small">{c.model}</td>
                        <td className="r num">
                          {formatCount(c.input_tokens)} / {formatCount(c.output_tokens)}
                        </td>
                        <td className="r num">{c.latency_ms === null ? '—' : `${formatCount(c.latency_ms)} ms`}</td>
                        <td className={c.outcome === 'ok' ? '' : 'bad'}>{c.outcome}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </>
        );
      }}
    </Async>
  );
}
