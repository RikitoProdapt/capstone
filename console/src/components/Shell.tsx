import { useEffect, useState, type ReactNode } from 'react';
import { useSession } from '../lib/app';
import { roleLabel, type ViewKey } from '../lib/logic';

const LABEL: Record<ViewKey, string> = {
  incidents: 'Incidents',
  ranking: 'Deviations',
  tariffs: 'Tariffs',
  bill: 'Bills',
  search: 'Search',
  approvals: 'Approvals',
  copilot: 'Copilot',
  ops: 'Operations',
  audit: 'Audit',
};

export function Shell({ views, current, children }: { views: ViewKey[]; current: string; children: ReactNode }) {
  const { me, logout, ctx } = useSession();
  const [reachable, setReachable] = useState(true);
  useEffect(() => ctx.client.onReachability(setReachable), [ctx]);

  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <nav className="rail" aria-label="Screens">
        <p className="brand">Revenue Assurance</p>
        <ul>
          {views.map((v) => (
            <li key={v}>
              <a href={`#/${v}`} aria-current={current === v ? 'page' : undefined}>
                {LABEL[v]}
              </a>
            </li>
          ))}
        </ul>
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
