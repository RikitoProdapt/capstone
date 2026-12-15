// インシデントの一覧。分析担当が「どれから手を付けるか」を決める画面。
// 状態で分け(既定は対応中)、影響の大きい順に並べる。新しく開いたインシデントの行には、一度だけ光が通る。
import { useEffect, useMemo, useState } from 'react';
import type { Incident } from '../api/types';
import { href, useApi, useAsync } from '../lib/app';
import { formatCount, formatScore, since, statusLabel, statusTag } from '../lib/format';
import { orderIncidents } from '../lib/logic';
import { markSeen } from '../lib/seen';
import { Amount, Async, CauseMark, Est, PageHead, SigChips } from '../components/bits';

// 既に見たインシデント。画面を行き来しても、同じ行に二度は光を通さない。
let seen: Set<string> | null = null;

const TABS = [
  { key: 'active', label: 'Active', match: (i: Incident) => i.status === 'open' || i.status === 'confirmed' },
  { key: 'mitigated', label: 'Mitigated', match: (i: Incident) => i.status === 'mitigated' },
  { key: 'closed', label: 'Closed', match: (i: Incident) => i.status === 'closed' || i.status === 'merged' },
] as const;
type TabKey = (typeof TABS)[number]['key'];

export function Incidents() {
  const api = useApi();
  const state = useAsync((s) => api.incidents(s), [], 15_000);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [tab, setTab] = useState<TabKey>('active');

  useEffect(() => {
    if (!state.data) return;
    const ids = state.data.map((i) => i.incident_id);
    markSeen(ids); // 一覧に出たものは見たことにする(案内の数を消す)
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

  const all = state.data ?? [];
  const current = TABS.find((t) => t.key === tab)!;
  const rows = useMemo(() => orderIncidents(all.filter(current.match)), [all, current]);

  return (
    <>
      <PageHead
        title="Incidents"
        right={
          <div className="segmented" role="tablist" aria-label="Status">
            {TABS.map((t) => (
              <button key={t.key} type="button" role="tab" aria-selected={tab === t.key} className={tab === t.key ? 'on' : ''} onClick={() => setTab(t.key)}>
                {t.label} <span className="num">{formatCount(all.filter(t.match).length)}</span>
              </button>
            ))}
          </div>
        }
      />
      <Async state={state} isEmpty={() => rows.length === 0} empty={tab === 'active' ? 'No active incidents' : 'None'}>
        {() => (
          <table className="rows board">
            <thead>
              <tr>
                <th scope="col">Incident</th>
                <th scope="col">Likely cause</th>
                <th scope="col" className="r">Subscribers</th>
                <th scope="col" className="r">Overcharge</th>
                <th scope="col" className="r">Leakage</th>
                <th scope="col" className="r">Alarms</th>
                <th scope="col" className="r">Age</th>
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
          {fresh && <span className="tag attn">New</span>}
          {i.status !== 'open' && <span className={statusTag(i.status)}>{statusLabel(i.status)}</span>}
          <SigChips pairs={i.signature} />
        </div>
      </th>
      <td>
        {top ? (
          <>
            <CauseMark cause={i.confirmed_cause ?? top.cause} />
            {!i.confirmed_cause && <span className="num dim"> {formatScore(top.score)}</span>}
          </>
        ) : (
          <span className="faint">—</span>
        )}
      </td>
      <td className="r num">
        {formatCount(i.impact.subscribers)}
        {i.impact.estimated && <Est />}
      </td>
      <td className="r">
        <Amount value={i.impact.amount_over} side="over" />
      </td>
      <td className="r">
        <Amount value={i.impact.amount_under} side="under" />
      </td>
      <td className="r num">{formatCount(i.alarm_count)}</td>
      <td className="r num">{since(i.first_alarm_at)}</td>
    </tr>
  );
}
