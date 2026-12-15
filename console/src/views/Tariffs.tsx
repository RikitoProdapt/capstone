// タリフ。分析担当が「料金変更のどれが異常に合うか」を決める画面(console/WORKFLOWS.md の T1)。
// 期間の料金変更を新しい順に並べ、同じタリフを特徴に持つ対応中のインシデントを横に出す。
import { useMemo, useState } from 'react';
import type { Incident } from '../api/types';
import { href, useApi, useAsync, useSession } from '../lib/app';
import { formatCount, formatDuration, formatTime } from '../lib/format';
import { hasRole } from '../lib/logic';
import { Async, PageHead } from '../components/bits';

const PERIODS = [1, 7, 30, 90];
const CHANGE_KIND: Record<string, string> = { document: 'Document revision', config_release: 'Config release', rollback: 'Rollback' };

export function TariffsView({ query }: { query: URLSearchParams }) {
  const api = useApi();
  const { me } = useSession();
  const [days, setDays] = useState(7);
  const plan = query.get('plan') ?? '';
  const state = useAsync((s) => api.tariffChanges(days, s), [days]);
  // インシデントを読めるのは分析担当と承認者だけ。お客様対応には横の列を出さない。
  const seesIncidents = hasRole(me, 'ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance');
  const incidents = useAsync((s) => (seesIncidents ? api.incidents(s) : Promise.resolve([] as Incident[])), [seesIncidents]);
  const byTariff = useMemo(() => {
    const m = new Map<string, Incident[]>();
    for (const i of incidents.data ?? []) {
      if (i.status === 'closed' || i.status === 'merged') continue;
      const t = i.signature.find((p) => p.column === 'tariff_id')?.value;
      if (t) m.set(t, [...(m.get(t) ?? []), i]);
    }
    return m;
  }, [incidents.data]);
  // インシデントごとに、最初のアラームの前でいちばん近い料金変更(原因の候補)
  const closest = useMemo(() => {
    const best = new Map<string, { key: string; gap: number }>();
    for (const t of state.data ?? []) {
      for (const i of byTariff.get(t.tariff_id) ?? []) {
        const gap = (Date.parse(i.first_alarm_at) - Date.parse(t.changed_at)) / 1000;
        const cur = best.get(i.incident_id);
        if (gap >= 0 && (!cur || gap < cur.gap)) best.set(i.incident_id, { key: changeKey(t), gap });
      }
    }
    return new Set([...best.values()].map((b) => b.key));
  }, [state.data, byTariff]);

  return (
    <>
      <PageHead
        title="Tariffs"
        right={
          <div className="segmented" role="tablist" aria-label="Period">
            {PERIODS.map((d) => (
              <button key={d} type="button" role="tab" aria-selected={days === d} className={days === d ? 'on' : ''} onClick={() => setDays(d)}>
                {d === 1 ? '24h' : `${d} days`}
              </button>
            ))}
          </div>
        }
      />
      <Async state={state} isEmpty={(d) => d.length === 0} empty="No changes in this period">
        {(list) => {
          const rows = [...list].sort((a, b) => b.changed_at.localeCompare(a.changed_at));
          return (
            <table className="rows board">
              <thead>
                <tr>
                  <th scope="col">Tariff</th>
                  <th scope="col">Change</th>
                  <th scope="col">Version</th>
                  <th scope="col">Time (UTC)</th>
                  <th scope="col">Source</th>
                  {seesIncidents && <th scope="col">Active incidents</th>}
                  {seesIncidents && <th scope="col" className="r">Before first alarm</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((t) => {
                  const related = byTariff.get(t.tariff_id) ?? [];
                  const match = closest.has(changeKey(t));
                  const cls = [plan && plan === t.tariff_id ? 'picked' : '', match ? 'match' : ''].filter(Boolean).join(' ');
                  return (
                    <tr key={changeKey(t)} className={cls || undefined}>
                      <th scope="row">
                        <a className="mono" href={`#/tariffs/${encodeURIComponent(t.tariff_id)}?${t.kind === 'document' ? `version=${encodeURIComponent(t.version)}` : `at=${t.changed_at.slice(0, 10)}`}`}>
                          {t.tariff_id}
                        </a>
                        {t.tariff_name && <div className="dim small">{t.tariff_name}</div>}
                      </th>
                      <td className="nw">{CHANGE_KIND[t.kind] ?? t.kind}</td>
                      <td className="mono">
                        {/^v/.test(t.version) ? t.version : `v${t.version}`}
                        {match && <span className="tag active">Closest to alarms</span>}
                      </td>
                      <td className="num">{formatTime(t.changed_at)}</td>
                      <td className="mono dim small">{t.source}</td>
                      {seesIncidents && (
                        <td>
                          {related.length === 0 ? (
                            <span className="faint">—</span>
                          ) : (
                            <ul className="linked">
                              {related.map((i) => (
                                <li key={i.incident_id}>
                                  <a href={href('incidents', i.incident_id)}>{i.title}</a>{' '}
                                  <span className="dim small num">{formatCount(i.alarm_count)} alarms</span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </td>
                      )}
                      {seesIncidents && (
                        <td className="r num">
                          {related.length === 0 ? (
                            <span className="faint">—</span>
                          ) : (
                            <ul className="linked">
                              {related.map((i) => {
                                const gap = (Date.parse(i.first_alarm_at) - Date.parse(t.changed_at)) / 1000;
                                return <li key={i.incident_id}>{gap >= 0 ? formatDuration(gap) : <span className="faint">after</span>}</li>;
                              })}
                            </ul>
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          );
        }}
      </Async>
    </>
  );
}

function changeKey(t: { change_id: string; tariff_id: string; version: string }): string {
  return `${t.change_id}|${t.tariff_id}|${t.version}`;
}
