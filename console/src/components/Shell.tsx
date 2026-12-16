import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useApi, useAsync, useSession } from '../lib/app';
import { unseen } from '../lib/seen';
import { roleLabel, type ViewKey } from '../lib/logic';

const LABEL: Record<ViewKey, string> = {
  incidents: 'Incidents',
  ranking: 'Deviations',
  tariffs: 'Tariffs',
  bill: 'Bills',
  search: 'Search',
  approvals: 'Approvals',
  ops: 'Operations',
  live: 'Live',
  audit: 'Audit',
};

// 主の流れの画面。ほかは「More」に畳む(機能は残す)。主の画面を1つも持たない役割(セキュリティ管理など)は、全部を並べる
const MAIN: ViewKey[] = ['incidents', 'approvals', 'bill'];

export function Shell({ views, current, children }: { views: ViewKey[]; current: string; children: ReactNode }) {
  const hasMain = views.some((v) => MAIN.includes(v));
  // 主の画面は流れの順(Incidents → Approvals → Bills)
  const main = hasMain ? MAIN.filter((v) => views.includes(v)) : views;
  const more = hasMain ? views.filter((v) => !MAIN.includes(v)) : [];
  const { me, logout, ctx } = useSession();
  const [reachable, setReachable] = useState(true);
  useEffect(() => ctx.client.onReachability(setReachable), [ctx]);
  // 新しいインシデントの数(L1)。一覧を読める役割だけ、30 秒ごとに読み直す。
  const api = useApi();
  const watches = views.includes('incidents');
  const list = useAsync((s) => (watches ? api.incidents(s) : Promise.resolve([])), [watches], watches ? 30_000 : undefined);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const on = () => setTick((t) => t + 1);
    window.addEventListener('ra-seen', on);
    return () => window.removeEventListener('ra-seen', on);
  }, []);
  const fresh = useMemo(
    // 読めるまでは数えない(空の一覧で「全部見た」と覚えてしまわないように)
    () => (list.data ? unseen(list.data.filter((i) => i.status === 'open' || i.status === 'confirmed').map((i) => i.incident_id)).length : 0),
    // tick: 一覧で見たら数え直す
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [list.data, tick],
  );

  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <nav className="rail" aria-label="Screens">
        <p className="brand">Revenue Assurance</p>
        <ul>
          {main.map((v) => (
            <li key={v}>
              <a href={`#/${v}`} aria-current={current === v ? 'page' : undefined}>
                {LABEL[v]}
                {v === 'incidents' && fresh > 0 && (
                  <span className="badge" aria-label={`${fresh} new`}>
                    {fresh}
                  </span>
                )}
              </a>
            </li>
          ))}
        </ul>
        {/* 主の流れ(Incidents → Approvals → Bills)で使わない画面は、畳んだ「More」の中。開いている画面がここなら開いておく */}
        {more.length > 0 && (
          <details className="rail-more" open={more.includes(current as ViewKey)}>
            <summary>More</summary>
            <ul>
              {more.map((v) => (
                <li key={v}>
                  <a href={`#/${v}`} aria-current={current === v ? 'page' : undefined}>
                    {LABEL[v]}
                  </a>
                </li>
              ))}
            </ul>
          </details>
        )}
        <div className="who">
          <p>{me.display_name}</p>
          <p className="dim small">{me.roles.map(roleLabel).join(', ')}</p>
          {me.circle && <p className="dim small mono">{me.circle}</p>}
          {ctx.fixtures && <p className="tag">Synthetic data</p>}
          <button type="button" className="btn quiet" onClick={logout}>
            Sign out
          </button>
        </div>
      </nav>
      <main id="main" tabIndex={-1}>
        {!reachable && (
          <p className="stale" role="status">
            Offline · showing last loaded data
          </p>
        )}
        {children}
      </main>
      {/* 下端の光。AI が考えている間だけ出る(body.ai-working)。ふだんは出さない。 */}
      <div className="energy-edge" aria-hidden="true" />
    </div>
  );
}
