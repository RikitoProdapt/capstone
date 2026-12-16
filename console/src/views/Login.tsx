import { useEffect, useState, type FormEvent } from 'react';
import type { Me } from '../api/types';
import { useAction, type AppCtx } from '../lib/app';
import { InlineError } from '../components/bits';

export function Login({ ctx, notice, onLogin }: { ctx: AppCtx; notice: string | null; onLogin: (me: Me) => void }) {
  const [userId, setUserId] = useState('');
  const [password, setPassword] = useState('');
  // デモ用の環境だけ、利用者を選ぶだけで入れる(サーバーが DEMO_LOGIN=on のときに一覧を返す。ほかの環境では出ない)
  const [demo, setDemo] = useState<DemoUser[] | null>(null);
  useEffect(() => {
    void ctx.api.demoUsers().then(setDemo);
  }, [ctx]);
  const login = useAction(async (u: string, p: string | null) => {
    const r = p === null ? await ctx.api.demoLogin(u) : await ctx.api.login(u, p);
    // 上限(limits)は /me にだけある。読めなければ、ログインの応答の利用者で入る
    onLogin(await ctx.api.me().catch(() => r.user));
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    void login.run(userId.trim(), password).then(() => setPassword(''));
  }

  return (
    <main className="login">
      <h1>Revenue Assurance</h1>
      {notice && (
        <p className="stale" role="status">
          {notice}
        </p>
      )}
      <form onSubmit={submit} className="form">
        <label>
          User ID
          <input value={userId} onChange={(e) => setUserId(e.target.value)} autoComplete="username" required autoFocus />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        <InlineError error={login.error} />
        <button type="submit" className="btn primary" disabled={login.busy}>
          {login.busy ? 'Signing in' : 'Sign in'}
        </button>
      </form>
      {demo && demo.length > 0 && <DemoUsers users={demo} synthetic={ctx.fixtures} onPick={(u) => void login.run(u, null)} />}
    </main>
  );
}

type DemoUser = { user_id: string; display_name: string; roles: string[] };

const FLOW_ROLES = ['ra_analyst', 'approver_ops', 'approver_finance', 'care_agent'];

function DemoUsers({ users, synthetic, onPick }: { users: DemoUser[]; synthetic: boolean; onPick: (userId: string) => void }) {
  const inFlow = (u: DemoUser) => u.roles.length === 1 && FLOW_ROLES.includes(u.roles[0]!);
  const flow = users.filter(inFlow);
  const others = users.filter((u) => !inFlow(u));
  const pick = (u: DemoUser) => (
    <li key={u.user_id}>
      <button type="button" className="btn quiet" onClick={() => onPick(u.user_id)}>
        <span className="mono">{u.user_id}</span>
        <span className="dim small">{u.roles.join(', ')}</span>
      </button>
    </li>
  );
  return (
    <section className="fixture-users" aria-label="Demo users">
      <p className="tag">{synthetic ? 'Synthetic data' : 'Demo · sign in without a password'}</p>
      <ul>{flow.map(pick)}</ul>
      {/* 主の流れで使わない役割(不正調査、相手先・販売店の窓口、セキュリティ管理)は畳む */}
      {others.length > 0 && (
        <details className="other-users">
          <summary className="dim small">Other roles</summary>
          <ul>{others.map(pick)}</ul>
        </details>
      )}
    </section>
  );
}
