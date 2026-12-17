// 程度側の表。見るもの × 軸 ごとに、指定した幅の値を過去と比べて並べる。線(しきい値)も良し悪しの色もない。
// 幅・終わり・時点はここで決めて問い合わせる(サーバーは表を持たない)。見張りのエージェントも同じ表を読む。
import { useMemo, useState } from 'react';
import type { DegreeTable, DegreeYardstick, Incident } from '../api/types';
import { href, useApi, useAsync } from '../lib/app';
import { basisLabel, columnLabel, formatNumber, formatTime, measureLabel, watchLabel } from '../lib/format';
import { deviation, outsidePast } from '../lib/logic';
import { Async, PageHead } from '../components/bits';

const WIDTHS = [
  { minutes: 15, label: '15 min' },
  { minutes: 60, label: '1 hour' },
  { minutes: 360, label: '6 hours' },
  { minutes: 1440, label: '1 day' },
  { minutes: 10080, label: '1 week' },
];

/** datetime-local の値(UTC として読む)⇄ ISO */
const toIso = (local: string) => (local ? new Date(`${local}:00Z`).toISOString() : undefined);

export function RankingView() {
  const api = useApi();
  const [width, setWidth] = useState(60);
  const [end, setEnd] = useState('');
  const [asOf, setAsOf] = useState('');
  const [watch, setWatch] = useState('');
  const query = { width_minutes: width, end: toIso(end), as_of: toIso(asOf), watch: watch || undefined, limit: 10 };
  // 終わりを指定しないときは「いま」なので、少しずつ読み直す
  const state = useAsync((s) => api.degreeTables(query, s), [query], end ? undefined : 60_000);
  const incidents = useAsync((s) => api.incidents(s), []);
  const open = (incidents.data ?? []).filter((i) => i.status !== 'closed' && i.status !== 'merged');
  const d = state.data;
  const tables = useMemo(() => {
    if (!d) return [];
    return [...d.tables].sort(
      (a, b) => deviation(b.rows[0]?.bases[d.rank_by]) - deviation(a.rows[0]?.bases[d.rank_by]) || a.watch.localeCompare(b.watch),
    );
  }, [d]);

  return (
    <>
      <PageHead
        title="Deviations"
        sub={
          d && (
            <span className="meta num">
              {formatTime(new Date(Date.parse(d.end) - d.width_seconds * 1000).toISOString())} – {formatTime(d.end)} UTC · as of {formatTime(d.as_of)}
            </span>
          )
        }
      />
      <form className="degree-controls" onSubmit={(e) => e.preventDefault()} aria-label="Range">
        <div className="field">
          <label htmlFor="deg-width">Window</label>
          <select id="deg-width" value={width} onChange={(e) => setWidth(Number(e.target.value))}>
            {WIDTHS.map((w) => (
              <option key={w.minutes} value={w.minutes}>
                {w.label}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="deg-end">End (UTC)</label>
          <input id="deg-end" type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="deg-asof">As of (UTC)</label>
          <input id="deg-asof" type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="deg-watch">Source</label>
          <select id="deg-watch" value={watch} onChange={(e) => setWatch(e.target.value)}>
            <option value="">All</option>
            {['usage', 'files', 'recharge', 'log', 'settlement'].map((w) => (
              <option key={w} value={w}>
                {watchLabel(w)}
              </option>
            ))}
          </select>
        </div>
      </form>
      <Async state={state} isEmpty={() => tables.length === 0} empty="No comparable records">
        {() => (
          <>
            {tables.map((t) => (
              <TableBlock key={`${t.watch}/${t.measure}/${t.axis}`} t={t} bases={d!.bases} rankBy={d!.rank_by} periods={d!.periods[t.watch] ?? {}} incidents={open} />
            ))}
          </>
        )}
      </Async>
    </>
  );
}

function TableBlock({
  t,
  bases,
  rankBy,
  periods,
  incidents,
}: {
  t: DegreeTable;
  bases: string[];
  rankBy: string;
  periods: Record<string, number>;
  incidents: Incident[];
}) {
  // 同じ軸の同じ値を特徴に持つ、対応中のインシデント(この変化を調べた先。V1 → D2)
  const related = (value: string) => incidents.filter((i) => i.signature.some((p) => p.column === t.axis && p.value === value));
  const id = `d-${t.watch}-${t.measure}-${t.axis}`;
  // 物差しはどの表でも同じ(z 100 で端)。表ごとの最大で割ると、小さな変化も端まで伸びる
  const scale = 100;
  const others = bases.filter((b) => b !== rankBy);
  return (
    <section className="block" aria-labelledby={id}>
      <h2 id={id}>
        {watchLabel(t.watch)} · {measureLabel(t.measure)} · {columnLabel(t.axis)}
        <span className="tag num">
          {t.values} values
          {bases.map((b) => (
            <span key={b}>
              {` · ${basisLabel(b).toLowerCase()} ×${periods[b] ?? 0}`}
            </span>
          ))}
        </span>
      </h2>
      <table className="rows ranking">
        <thead>
          <tr>
            <th scope="col">Value</th>
            <th scope="col" className="r">Now</th>
            {/* 並べ替えの基準の比較を最初に置き、その棒を隣に。ほかの比較は後ろ(狭い幅では基準の欄に重ねる) */}
            <th scope="col" className="r">
              {basisLabel(rankBy)}
              {others.length > 0 && <span className="narrow-only">{'\u00a0· '}{others.map((o) => basisLabel(o).toLowerCase()).join(' · ')}</span>}
            </th>
            <th scope="col" className="bar-col">
              Deviation
            </th>
            {others.map((b) => (
              <th key={b} scope="col" className="r opt">
                {basisLabel(b)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {t.rows.map((r) => {
            const dev = deviation(r.bases[rankBy]);
            // 長さは対数(z 3 と z 100 を同じ欄で比べられるように)。向きは中央から右(増えた)・左(減った)
            const widthPct = dev === Infinity ? 100 : dev > 0 ? Math.min(100, (Math.log1p(dev) / Math.log1p(scale)) * 100) : 0;
            const z = r.bases[rankBy]?.z;
            return (
              <tr key={r.value}>
                <th scope="row" className="mono nw">
                  {r.value || '(empty)'}
                  {related(r.value).map((i) => (
                    <a key={i.incident_id} className="mono small rank-inc" href={href('incidents', i.incident_id)}>
                      {i.incident_id}
                    </a>
                  ))}
                </th>
                <td className="r num">{r.now === null ? '—' : formatNumber(r.now)}</td>
                <td className="r num dim">
                  {/* 狭い幅では、比較ごとに名前を付けた塊にして、外した列の比較もこの欄に重ねる(黙って消さない) */}
                  {others.length > 0 && <span className="narrow-only basis-name">{basisLabel(rankBy)}</span>}
                  <Yard now={r.now} y={r.bases[rankBy]} />
                  {others.map((o) => (
                    <span key={o} className="narrow-only other-basis">
                      <span className="basis-name">{basisLabel(o)}</span>
                      <Yard now={r.now} y={r.bases[o]} />
                    </span>
                  ))}
                </td>
                <td className="bar-col">
                  <span
                    className={`bar ${(z ?? 0) < 0 || (r.now ?? 0) < (r.bases[rankBy]?.median ?? 0) ? 'neg' : 'pos'}${outsidePast(r.now, r.bases[rankBy]) ? ' out' : ''}`}
                    aria-hidden="true"
                  >
                    <span style={{ width: `${widthPct / 2}%` }} />
                  </span>
                </td>
                {others.map((b) => (
                  <td key={b} className="r num dim opt">
                    <Yard now={r.now} y={r.bases[b]} />
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function Yard({ now, y }: { now: number | null; y: DegreeYardstick | undefined }) {
  if (!y || y.median === undefined) return <span className="yard faint">no history</span>;
  const out = outsidePast(now, y);
  return (
    <span className="yard">
      <span>
        {y.beyond ? 'flat history' : typeof y.z === 'number' ? `z ${y.z.toFixed(1)}` : '—'}
        {out && <span className="tag warn">{out === 'above' ? 'Above range' : 'Below range'}</span>}
      </span>
      <span className="sub">
        median {formatNumber(y.median)} · {formatNumber(y.min)}–{formatNumber(y.max)}
      </span>
    </span>
  );
}
