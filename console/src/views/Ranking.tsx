// 程度側の表。見るもの × 軸 ごとに、指定した幅の値を過去と比べて並べる。線(しきい値)も良し悪しの色もない。
// 幅・終わり・時点はここで決めて問い合わせる(サーバーは表を持たない)。見張りのエージェントも同じ表を読む。
import { useMemo, useState } from 'react';
import type { DegreeTable, DegreeYardstick } from '../api/types';
import { useApi, useAsync } from '../lib/app';
import { basisLabel, columnLabel, formatNumber, formatTime, measureLabel, watchLabel } from '../lib/format';
import { deviation, outsidePast } from '../lib/logic';
import { Async, PageHead } from '../components/bits';

const WIDTHS = [
  { minutes: 15, label: '15分' },
  { minutes: 60, label: '1時間' },
  { minutes: 360, label: '6時間' },
  { minutes: 1440, label: '1日' },
  { minutes: 10080, label: '1週間' },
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
        title="程度側の表"
        sub={
          <>
            指定した幅の値を、前の日と前の週の同じ曜日の同じ幅と比べます。どちらも、同じ時点までに届いていた分どうしです。
            過去から離れている順に並べます。線はありません。
            {d && (
              <span className="mono">
                {' '}
                {formatTime(new Date(Date.parse(d.end) - d.width_seconds * 1000).toISOString())} 〜 {formatTime(d.end)} UTC(時点 {formatTime(d.as_of)})
              </span>
            )}
          </>
        }
      />
      <form className="degree-controls" onSubmit={(e) => e.preventDefault()} aria-label="表の範囲">
        <div className="field">
          <label htmlFor="deg-width">幅</label>
          <select id="deg-width" value={width} onChange={(e) => setWidth(Number(e.target.value))}>
            {WIDTHS.map((w) => (
              <option key={w.minutes} value={w.minutes}>
                {w.label}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="deg-end">終わり(UTC。空ならいま)</label>
          <input id="deg-end" type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="deg-asof">時点(UTC。空なら終わり)</label>
          <input id="deg-asof" type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="deg-watch">見るもの</label>
          <select id="deg-watch" value={watch} onChange={(e) => setWatch(e.target.value)}>
            <option value="">すべて</option>
            {['usage', 'files', 'recharge', 'log', 'settlement'].map((w) => (
              <option key={w} value={w}>
                {watchLabel(w)}
              </option>
            ))}
          </select>
        </div>
      </form>
      <Async state={state} isEmpty={() => tables.length === 0} empty="この範囲には、比べられる記録がありません。">
        {() => (
          <>
            {tables.map((t) => (
              <TableBlock key={`${t.watch}/${t.measure}/${t.axis}`} t={t} bases={d!.bases} rankBy={d!.rank_by} periods={d!.periods[t.watch] ?? {}} />
            ))}
          </>
        )}
      </Async>
    </>
  );
}

function TableBlock({ t, bases, rankBy, periods }: { t: DegreeTable; bases: string[]; rankBy: string; periods: Record<string, number> }) {
  const id = `d-${t.watch}-${t.measure}-${t.axis}`;
  const finite = t.rows.map((r) => deviation(r.bases[rankBy])).filter((x) => Number.isFinite(x) && x > 0);
  const scale = finite.length ? Math.max(...finite) : 1;
  return (
    <section className="block" aria-labelledby={id}>
      <h2 id={id}>
        {watchLabel(t.watch)} ・ {measureLabel(t.measure)} ・ {columnLabel(t.axis)}
        <span className="tag">
          値 {t.values} ・ 過去 {bases.map((b) => `${basisLabel(b)} ${periods[b] ?? 0} 回`).join(' / ')}
        </span>
      </h2>
      <table className="rows ranking">
        <thead>
          <tr>
            <th scope="col">値</th>
            <th scope="col" className="r">いま</th>
            {bases.map((b) => (
              <th key={b} scope="col" className="r">
                {basisLabel(b)}
              </th>
            ))}
            <th scope="col" className="bar-col">
              離れ方({basisLabel(rankBy)})
            </th>
          </tr>
        </thead>
        <tbody>
          {t.rows.map((r) => {
            const dev = deviation(r.bases[rankBy]);
            const widthPct = dev === Infinity ? 100 : dev > 0 ? Math.min(100, (dev / scale) * 100) : 0;
            const z = r.bases[rankBy]?.z;
            return (
              <tr key={r.value}>
                <th scope="row" className="mono">
                  {r.value || '(空)'}
                </th>
                <td className="r num">{r.now === null ? '—' : formatNumber(r.now)}</td>
                {bases.map((b) => (
                  <td key={b} className="r num dim">
                    <Yard now={r.now} y={r.bases[b]} />
                  </td>
                ))}
                <td className="bar-col">
                  <span className={`bar ${(z ?? 0) < 0 || (r.now ?? 0) < (r.bases[rankBy]?.median ?? 0) ? 'neg' : 'pos'}`} aria-hidden="true">
                    <span style={{ width: `${widthPct}%` }} />
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function Yard({ now, y }: { now: number | null; y: DegreeYardstick | undefined }) {
  if (!y || y.median === undefined) return <span className="yard">過去が足りない</span>;
  const out = outsidePast(now, y);
  return (
    <span className="yard">
      <span>
        {y.beyond ? '過去は一定' : typeof y.z === 'number' ? `z ${y.z.toFixed(1)}` : '—'}
        {out && <span className="tag">{out === 'above' ? '過去の範囲より上' : '過去の範囲より下'}</span>}
      </span>
      <span className="sub">
        中央 {formatNumber(y.median)}(範囲 {formatNumber(y.min)}〜{formatNumber(y.max)})
      </span>
    </span>
  );
}
