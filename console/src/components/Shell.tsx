import { useEffect, useState, type ReactNode } from 'react';
import { useSession } from '../lib/app';
import { roleLabel, type ViewKey } from '../lib/logic';

const LABEL: Record<ViewKey, string> = {
  incidents: 'インシデント',
  ranking: '順位表',
  bill: '請求の説明',
  search: '検索',
  approvals: '承認待ち',
  copilot: 'Copilot',
  ops: '運用',
};

export function Shell({ views, current, children }: { views: ViewKey[]; current: string; children: ReactNode }) {
  const { me, logout, ctx } = useSession();
  const [reachable, setReachable] = useState(true);
  useEffect(() => ctx.client.onReachability(setReachable), [ctx]);

  return (
    <div className="shell">
      <a className="skip" href="#main">
        本文へ
      </a>
      <nav className="rail" aria-label="画面">
        <p className="brand">収益保証</p>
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
          <p className="dim small">{me.roles.map(roleLabel).join('・')}</p>
          {me.circle && <p className="dim small mono">{me.circle}</p>}
          {ctx.fixtures && <p className="tag">合成データ</p>}
          <button type="button" className="btn quiet" onClick={logout}>
            ログアウト
          </button>
        </div>
      </nav>
      <main id="main" tabIndex={-1}>
        {!reachable && (
          <p className="stale" role="status">
            サーバーに届いていません。表示は最後に読めた内容です。
          </p>
        )}
        {children}
      </main>
      {/* 検知が動いていることを示す下端の光。サーバーに届かない間は消える。 */}
      <div className={`energy-edge${reachable ? '' : ' off'}`} aria-hidden="true" />
    </div>
  );
}
