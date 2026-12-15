import { useState, type FormEvent } from 'react';
import type { Me } from '../api/types';
import { useAction, type AppCtx } from '../lib/app';
import { InlineError } from '../components/bits';

export function Login({ ctx, notice, onLogin }: { ctx: AppCtx; notice: string | null; onLogin: (me: Me) => void }) {
  const [userId, setUserId] = useState('');
  const [password, setPassword] = useState('');
  const login = useAction(async (u: string, p: string) => {
    const r = await ctx.api.login(u, p);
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
      {ctx.fixtures && <FixtureUsers users={ctx.fixtureUsers} onPick={(u) => void login.run(u, 'fixture')} />}
    </main>
  );
}

function FixtureUsers({ users, onPick }: { users: AppCtx['fixtureUsers']; onPick: (userId: string) => void }) {
  return (
    <section className="fixture-users" aria-label="Synthetic users">
      <p className="tag">Synthetic data</p>
      <ul>
        {users.map((u) => (
          <li key={u.user_id}>
            <button type="button" className="btn quiet" onClick={() => onPick(u.user_id)}>
              <span className="mono">{u.user_id}</span>
              <span className="dim small">{u.roles.join(', ')}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
