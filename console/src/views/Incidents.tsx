// インシデントの一覧。分析担当が「どれから手を付けるか」を決める画面。
// 状態で分け(既定は対応中)、影響の大きい順に並べる。新しく開いたインシデントの行には、一度だけ光が通る。
import { useEffect, useMemo, useState } from 'react';
import type { Incident, IncidentStatus, RemediationState } from '../api/types';
import { href, useApi, useAsync, useSession } from '../lib/app';
import { causeLabel, formatCount, since, statusLabel, statusTag, incidentEnd, openFor } from '../lib/format';
import { orderIncidents } from '../lib/logic';
import { markSeen } from '../lib/seen';
import { Amount, Async, CauseMark, Est, PageHead, SigChips } from '../components/bits';

// 既に見たインシデント。画面を行き来しても、同じ行に二度は光を通さない。
let seen: Set<string> | null = null;

// タブごとに、状態で絞ってサーバーから読む(手元で分けると、上限を超えた分がタブから欠ける)
const TABS: { key: 'active' | 'mitigated' | 'closed'; label: string; status: IncidentStatus[] }[] = [
  { key: 'active', label: 'Active', status: ['open', 'confirmed'] },
  { key: 'mitigated', label: 'Mitigated', status: ['mitigated'] },
  { key: 'closed', label: 'Closed', status: ['closed', 'merged'] },
];
type TabKey = (typeof TABS)[number]['key'];

// 是正の要約で、いちばん人の手のかかる状態(状態の色: 要対応は赤、待ちは注意、進行中は主役、済みは緑)
const REMEDIATION: Record<RemediationState, { text: string; tone: string }> = {
  needs_attention: { text: 'Needs attention', tone: 'attn' },
  failed: { text: 'Failed', tone: 'attn' },
  reversal_pending: { text: 'Reversal pending', tone: 'warn' },
  proposed: { text: 'Proposed', tone: 'active' },
  running: { text: 'Executing', tone: 'active' },
  done: { text: 'Reconciled', tone: 'ok' },
};

// 1日を過ぎても閉じていないものは、経過時間を注意の色にする
const STALE_MS = 24 * 3600 * 1000;

export function Incidents() {
  const api = useApi();
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [tab, setTab] = useState<TabKey>('active');
  const { me } = useSession();
  const [owner, setOwner] = useState<'all' | 'mine' | 'unassigned'>('all');
  const current = TABS.find((t) => t.key === tab)!;
  const page = useAsync(
    (s) => api.incidentPage({ status: current.status, assignee: owner === 'mine' ? me.user_id : undefined, unassigned: owner === 'unassigned' }, s),
    [tab, owner],
    15_000,
  );
  const state = { ...page, data: page.data?.items };

  useEffect(() => {
    if (!state.data) return;
    const ids = state.data.map((i) => i.incident_id);
    markSeen(ids); // 一覧に出たものは見たことにする(案内の数を消す)
    if (seen === null) {
      seen = new Set(ids);
      return;
    }
    const added = ids.filter((id) => !seen!.has(id));
    // 新しく開いたものに光を通すのは、対応中のタブだけ(閉じたものをタブで開いて「新規」とは言わない)
    if (tab !== 'active') {
      added.forEach((id) => seen!.add(id));
      return;
    }
    if (added.length) {
      added.forEach((id) => seen!.add(id));
      setFresh(new Set(added));
    }
  }, [state.data]);

  const rows = useMemo(() => orderIncidents(state.data ?? []), [state.data]);
  const counts = page.data?.counts ?? {};
  const countOf = (t: (typeof TABS)[number]) => t.status.reduce((n, st) => n + (counts[st] ?? 0), 0);

  return (
    <>
      <PageHead
        title="Incidents"
        right={
          <div className="head-actions">
          <div className="segmented" role="tablist" aria-label="Owner">
            {(['all', 'mine', 'unassigned'] as const).map((k) => (
              <button key={k} type="button" role="tab" aria-selected={owner === k} className={owner === k ? 'on' : ''} onClick={() => setOwner(k)}>
                {k === 'all' ? 'All' : k === 'mine' ? 'Mine' : 'Unassigned'}
              </button>
            ))}
          </div>
          <div className="segmented" role="tablist" aria-label="Status">
            {TABS.map((t) => (
              <button key={t.key} type="button" role="tab" aria-selected={tab === t.key} className={tab === t.key ? 'on' : ''} onClick={() => setTab(t.key)}>
                {t.label} <span className="num">{page.data ? formatCount(countOf(t)) : ''}</span>
              </button>
            ))}
          </div>
          </div>
        }
      />
      <Async state={state} isEmpty={() => rows.length === 0} empty={tab === 'active' ? 'No active incidents' : 'None'}>
        {() => (
          <div className="board-scroll">
          <table className="rows board incidents">
            {/* 列の幅を決めておく(タブや絞り込みを変えても、列の位置が動かない) */}
            <colgroup>
              <col className="c-title" />
              <col className="c-cause opt-narrow" />
              <col className="c-subs opt-narrow" />
              <col className="c-amount" />
              <col className="c-amount" />
              <col className="c-state" />
              <col className="c-num opt" />
              <col className="c-age" />
              <col className="c-owner opt-narrow" />
            </colgroup>
            <thead>
              <tr>
                <th scope="col">Incident</th>
                <th scope="col" className="opt-narrow">Cause</th>
                <th scope="col" className="r opt-narrow">Subscribers</th>
                <th scope="col" className="r">Overcharge</th>
                <th scope="col" className="r">Leakage</th>
                <th scope="col">Remediation</th>
                <th scope="col" className="r opt">Alarms</th>
                <th scope="col" className="r">{tab === 'closed' ? 'Open for' : 'Age'}</th>
                <th scope="col" className="opt-narrow">Owner</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((i) => (
                <Row key={i.incident_id} i={i} fresh={fresh.has(i.incident_id)} />
              ))}
            </tbody>
          </table>
          </div>
        )}
      </Async>
    </>
  );
}

function Row({ i, fresh }: { i: Incident; fresh: boolean }) {
  const top = i.causes[0];
  // 開いてから 24 時間を超えて、まだ手当てが終わっていない件。止まった是正があるか長く開いている件で担当が空なら、担当を決めるのが次の一手
  const stale = Date.now() - Date.parse(i.first_alarm_at) > STALE_MS && ['open', 'confirmed', 'mitigated'].includes(i.status);
  const needsOwner = (stale || i.remediation?.top === 'needs_attention') && i.status !== 'closed' && i.status !== 'merged';
  return (
    <tr className={fresh ? 'sweep' : undefined}>
      <th scope="row">
        <a className="row-link" href={href('incidents', i.incident_id)}>
          {i.title}
        </a>
        {top && i.status !== 'merged' && (
          <span className="cause-line">
            Cause {causeLabel(i.confirmed_cause ?? top.cause)}
            {i.confirmed_cause ? (
              <>
                {' '}
                <span className="tag ok">Confirmed</span>
              </>
            ) : (
              ' · likely'
            )}{' '}
            ·{' '}
            <span className="nw">
              {formatCount(i.impact.subscribers)} subscribers
              {i.impact.estimated && <Est />}
            </span>
          </span>
        )}
        <div className="row-sub">
          {fresh && <span className="tag attn">New</span>}
          {/* 狭い幅では、原因の列を外し、件名の下に出す */}

          {/* 原因の確定は原因の列に。ここは確定より先の状態だけ */}
          {i.status !== 'open' && i.status !== 'confirmed' && i.status !== 'merged' && <span className={statusTag(i.status)}>{statusLabel(i.status)}</span>}
          {i.status === 'merged' && i.merged_into && (
            <span className="small">
              <span className="tag">Merged</span> →{' '}
              <a className="mono" href={href('incidents', i.merged_into)}>
                {i.merged_into}
              </a>
            </span>
          )}
          <SigChips pairs={i.signature} />
          {/* 狭い幅では担当の列を外し、ここに出す */}
          <span className={`owner-line small ${!i.assigned_to && needsOwner ? 'warn-text' : 'dim'}`}>{i.assigned_to ? <span className="mono">{i.assigned_to}</span> : 'Unassigned'}</span>
        </div>
      </th>
      <td className="opt-narrow nowrap">
        {/* 統合した件は、統合先で判断する(原因の推定を残さない) */}
        {top && i.status !== 'merged' ? (
          <>
            <CauseMark cause={i.confirmed_cause ?? top.cause} />
            {/* 詳細と同じ書き分け: 確定前は likely を添える */}
            {/* 確定か推定かは、どちらも原因の名前の下の行に */}
            <div>{i.confirmed_cause ? <span className="tag ok">Confirmed</span> : <span className="dim small">likely</span>}</div>

          </>
        ) : (
          <span className="faint">—</span>
        )}
      </td>
      <td className="r num opt-narrow">
        {i.impact.subscribers ? formatCount(i.impact.subscribers) : <span className="faint">—</span>}
        {i.impact.estimated && <Est />}
      </td>
      <td className="r">
        <Amount value={i.impact.amount_over} side="over" />
      </td>
      <td className="r">
        <Amount value={i.impact.amount_under} side="under" />
      </td>
      <td>{i.remediation ? <span className={`tag ${REMEDIATION[i.remediation.top].tone}`}>{REMEDIATION[i.remediation.top].text}</span> : <span className="faint">—</span>}</td>
      <td className="r num opt">{i.alarm_count ? formatCount(i.alarm_count) : <span className="faint">—</span>}</td>
      <td className="r num">
        {incidentEnd(i) ? openFor(i.first_alarm_at, incidentEnd(i)) : since(i.first_alarm_at)}
        {stale && (
          <div>
            <span className="tag warn">Over 24h</span>
          </div>
        )}
      </td>
      <td className="small opt-narrow">{i.assigned_to ? <span className="mono">{i.assigned_to}</span> : <span className={needsOwner ? 'warn-text' : 'dim'}>Unassigned</span>}</td>
    </tr>
  );
}
