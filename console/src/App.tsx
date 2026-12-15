import { useEffect, useMemo, useState } from 'react';
import type { Me } from './api/types';
import { SessionContext, navigate, useRoute, type AppCtx } from './lib/app';
import { visibleViews, type ViewKey } from './lib/logic';
import { Shell } from './components/Shell';
import { Empty } from './components/bits';
import { Login } from './views/Login';
import { Incidents } from './views/Incidents';
import { IncidentDetailView } from './views/IncidentDetail';
import { RankingView } from './views/Ranking';
import { BillView } from './views/Bill';
import { SearchView } from './views/Search';
import { Approvals } from './views/Approvals';
import { CopilotView } from './views/Copilot';
import { Ops } from './views/Ops';
import { TariffsView } from './views/Tariffs';
import { TariffDocView } from './views/TariffDoc';
import { AuditView } from './views/Audit';

export function App({ ctx }: { ctx: AppCtx }) {
  const [me, setMe] = useState<Me | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const route = useRoute();

  useEffect(() => {
    // 401 はここ1か所でログイン画面に戻す。
    ctx.client.onUnauthorized = () => {
      setMe(null);
      setNotice('Session expired. Sign in again.');
    };
    return () => {
      ctx.client.onUnauthorized = null;
    };
  }, [ctx]);

  const first = me ? visibleViews(me)[0] : undefined;
  const atRoot = route.parts.length === 0;
  useEffect(() => {
    if (first && atRoot) navigate(`#/${first}`);
  }, [first, atRoot]);

  const session = useMemo(
    () =>
      me && {
        ctx,
        me,
        logout: () => {
          void ctx.api.logout().catch(() => undefined);
          setMe(null);
          setNotice(null);
        },
      },
    [ctx, me],
  );

  if (!me || !session) {
    return (
      <>
        <Login
          ctx={ctx}
          notice={notice}
          onLogin={(u) => {
            setNotice(null);
            setMe(u);
          }}
        />
        <div className="energy-edge" aria-hidden="true" />
      </>
    );
  }

  const views = visibleViews(me);
  const key = (route.parts[0] ?? '') as ViewKey | '';
  const allowed = key !== '' && views.includes(key);

  let body;
  if (!allowed) body = <Empty>{views.length ? 'Not available for your role' : 'No screens for your role'}</Empty>;
  else if (key === 'incidents') body = route.parts[1] ? <IncidentDetailView id={route.parts[1]} /> : <Incidents />;
  else if (key === 'ranking') body = <RankingView />;
  else if (key === 'tariffs') body = route.parts[1] ? <TariffDocView id={route.parts[1]} query={route.query} /> : <TariffsView query={route.query} />;
  else if (key === 'bill') body = <BillView token={route.parts[1] ?? ''} />;
  else if (key === 'search') body = <SearchView />;
  else if (key === 'approvals') body = <Approvals focus={route.query.get('id')} />;
  else if (key === 'copilot') body = <CopilotView query={route.query} />;
  else if (key === 'audit') body = <AuditView />;
  else body = <Ops />;

  return (
    <SessionContext.Provider value={session}>
      <Shell views={views} current={key}>
        {body}
      </Shell>
    </SessionContext.Provider>
  );
}
