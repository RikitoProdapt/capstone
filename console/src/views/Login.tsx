import { useState, type FormEvent } from 'react';
import type { Me } from '../api/types';
import { useAction, type AppCtx } from '../lib/app';
import { InlineError } from '../components/bits';

export function Login({ ctx, notice, onLogin }: { ctx: AppCtx; notice: string | null; onLogin: (me: Me) => void }) {
  const [userId, setUserId] = useState('');
  const [password, setPassword] = useState('');
  const login = useAction(async (u: string, p: string) => {
    const r = await ctx.api.login(u, p);
    onLogin(r.user);
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    void login.run(userId.trim(), password).then(() => setPassword(''));
  }

  return (
    <main className="login">
      <h1>収益保証コンソール</h1>
      <p className="dim">試作の代用 IdP でログインします。トークンはこのタブのメモリにだけ置き、閉じると消えます。</p>
      {notice && (
        <p className="stale" role="status">
          {notice}
        </p>
      )}
      <form onSubmit={submit} className="form">
        <label>
          ユーザー ID
          <input value={userId} onChange={(e) => setUserId(e.target.value)} autoComplete="username" required autoFocus />
        </label>
        <label>
          パスワード
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        <InlineError error={login.error} />
        <button type="submit" className="btn primary" disabled={login.busy}>
          {login.busy ? '確かめています' : 'ログイン'}
        </button>
      </form>
      {ctx.fixtures && <FixtureUsers users={ctx.fixtureUsers} onPick={(u) => void login.run(u, 'fixture')} />}
    </main>
  );
}

function FixtureUsers({ users, onPick }: { users: AppCtx['fixtureUsers']; onPick: (userId: string) => void }) {
  return (
    <section className="fixture-users" aria-label="合成データのユーザー">
      <p className="dim small">合成データのモードです。バックエンドには届きません。役割を選んで入れます。</p>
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
