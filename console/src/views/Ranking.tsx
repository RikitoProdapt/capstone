// 順位表。線(しきい値)も良し悪しの色もない。順番と大きさだけを見せる。
import { useMemo } from 'react';
import { useApi, useAsync } from '../lib/app';
import { columnLabel, formatNumber, formatShare, formatSigned, formatTime, measureLabel } from '../lib/format';
import { groupRanking, outsideOwnRange } from '../lib/logic';
import { Async, PageHead } from '../components/bits';

export function RankingView() {
  const api = useApi();
  const state = useAsync((s) => api.ranking(s), [], 20_000);
  const groups = useMemo(() => groupRanking(state.data?.entries ?? []), [state.data]);
  const w = state.data;

  return (
    <>
      <PageHead
        title="順位表"
        sub={
          <>
            いまの1時間を、過去の各日の同じ時刻帯と比べた差。全体の差に占める割合の大きい順です。しきい値はありません。
            {w?.window_end && (
              <span className="mono">
                {' '}
                {formatTime(new Date(Date.parse(w.window_end) - 3_600_000).toISOString())} 〜 {formatTime(w.window_end)} UTC
              </span>
            )}
          </>
        }
      />
      <Async state={state} isEmpty={() => groups.length === 0} empty="まだ順位表がありません。利用記録が届くと作られます。">
        {() => (
          <>
            {groups.map((g) => (
              <section key={g.measure} className="block" aria-labelledby={`m-${g.measure}`}>
                <h2 id={`m-${g.measure}`}>{measureLabel(g.measure)}</h2>
                <table className="rows ranking">
                  <thead>
                    <tr>
                      <th scope="col">カラム</th>
                      <th scope="col">値</th>
                      <th scope="col" className="r">いま</th>
                      <th scope="col" className="r">ふだんの中央値</th>
                      <th scope="col" className="r">ふだんの範囲</th>
                      <th scope="col" className="r">差</th>
                      <th scope="col" className="bar-col">大きさ</th>
                      <th scope="col" className="r">割合</th>
                    </tr>
                  </thead>
                  <tbody>
                    {g.entries.map((e) => {
                      const out = e.out_of_range ? (outsideOwnRange(e) ?? 'outside') : null;
                      const width = g.maxAbsDiff ? (Math.abs(e.diff) / g.maxAbsDiff) * 100 : 0;
                      return (
                        <tr key={e.column + e.value}>
                          <td className="dim">{columnLabel(e.column)}</td>
                          <th scope="row" className="mono">
                            {e.value}
                            {out && <span className="tag">{out === 'above' ? '自身の範囲より上' : out === 'below' ? '自身の範囲より下' : '自身の範囲の外'}</span>}
                          </th>
                          <td className="r num">{formatNumber(e.now)}</td>
                          <td className="r num dim">{formatNumber(e.usual_median)}</td>
                          <td className="r num dim">
                            {formatNumber(e.usual_min)}〜{formatNumber(e.usual_max)}
                          </td>
                          <td className="r num">{formatSigned(e.diff)}</td>
                          <td className="bar-col">
                            <span className={`bar ${e.diff < 0 ? 'neg' : 'pos'}`} aria-hidden="true">
                              <span style={{ width: `${width}%` }} />
                            </span>
                          </td>
                          <td className="r num">{formatShare(e.share)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </section>
            ))}
          </>
        )}
      </Async>
    </>
  );
}
