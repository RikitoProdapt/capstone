// インシデントの一覧。影響の大きい順。新しく開いたインシデントの行には、一度だけ光が通る。
import { useEffect, useMemo, useState } from 'react';
import type { Incident } from '../api/types';
import { href, useApi, useAsync } from '../lib/app';
import { formatCount, formatScore, since, statusLabel, statusTag } from '../lib/format';
import { orderIncidents } from '../lib/logic';
import { Amount, Async, CauseMark, Est, PageHead, SigChips } from '../components/bits';

// 既に見たインシデント。画面を行き来しても、同じ行に二度は光を通さない。
let seen: Set<string> | null = null;

export function Incidents() {
  const api = useApi();
  const state = useAsync((s) => api.incidents(s), [], 15_000);
  const [fresh, setFresh] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!state.data) return;
    const ids = state.data.map((i) => i.incident_id);
    if (seen === null) {
      seen = new Set(ids);
      return;
    }
    const added = ids.filter((id) => !seen!.has(id));
    if (added.length) {
      added.forEach((id) => seen!.add(id));
      setFresh(new Set(added));
    }
  }, [state.data]);

  const rows = useMemo(() => orderIncidents((state.data ?? []).filter((i) => i.status !== 'closed' && i.status !== 'merged')), [state.data]);

  return (
    <>
      <PageHead title="インシデント" sub="開いているものを、影響の大きい順に並べています。" />
      <Async state={state} isEmpty={() => rows.length === 0} empty="開いているインシデントはありません。検知は動いています。">
        {() => (
          <table className="rows board">
            <thead>
              <tr>
                <th scope="col">インシデント</th>
                <th scope="col">最有力の原因</th>
                <th scope="col" className="r">加入者</th>
                <th scope="col" className="r">取りすぎ</th>
                <th scope="col" className="r">取り漏れ</th>
                <th scope="col" className="r">アラーム</th>
                <th scope="col" className="r">最初のアラームから</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((i) => (
                <Row key={i.incident_id} i={i} fresh={fresh.has(i.incident_id)} />
              ))}
            </tbody>
          </table>
        )}
      </Async>
    </>
  );
}

function Row({ i, fresh }: { i: Incident; fresh: boolean }) {
  const top = i.causes[0];
  return (
    <tr className={fresh ? 'sweep' : undefined}>
      <th scope="row">
        <a className="row-link" href={href('incidents', i.incident_id)}>
          {i.title}
        </a>
        <div className="row-sub">
          <SigChips pairs={i.signature} />
          {i.status !== 'open' && <span className={statusTag(i.status)}>{statusLabel(i.status)}</span>}
          {fresh && <span className="tag attn">新規</span>}
        </div>
      </th>
      <td>
        {top ? (
          <>
            <CauseMark cause={i.confirmed_cause ?? top.cause} />
            <span className="num dim"> {i.confirmed_cause ? '確定' : formatScore(top.score)}</span>
          </>
        ) : (
          <span className="dim">判定中</span>
        )}
      </td>
      <td className="r num">
        {formatCount(i.impact.subscribers)}
        {i.impact.estimated && <Est />}
      </td>
      <td className="r">
        <Amount value={i.impact.amount_over} side="over" estimated={i.impact.estimated} />
      </td>
      <td className="r">
        <Amount value={i.impact.amount_under} side="under" estimated={i.impact.estimated} />
      </td>
      <td className="r num">{formatCount(i.alarm_count)}</td>
      <td className="r num">{since(i.first_alarm_at)}</td>
    </tr>
  );
}
