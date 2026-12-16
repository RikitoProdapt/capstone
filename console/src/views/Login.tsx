import { useEffect, useState, type FormEvent } from 'react';
import type { Me } from '../api/types';
import { useAction, type AppCtx } from '../lib/app';
import { InlineError } from '../components/bits';

const PASSPHRASE_KEY = 'ra.demo-passphrase';
const USERS_KEY = 'ra.demo-users';

export function Login({ ctx, notice, onLogin }: { ctx: AppCtx; notice: string | null; onLogin: (me: Me) => void }) {
  const [userId, setUserId] = useState('');
  const [password, setPassword] = useState('');
  // クイックログイン: 全員共通の合言葉を1回入れて、利用者を選ぶだけで入る(合言葉の無い環境では一覧が空で、出さない)
  // 一覧は前回の分をこのブラウザに覚えておき、開いた瞬間に出す。裏で読み直して差し替える
  const [demo, setDemo] = useState<DemoUser[] | null>(() => {
    try {
      const v: unknown = JSON.parse(localStorage.getItem(USERS_KEY) ?? 'null');
      return Array.isArray(v) ? (v as DemoUser[]) : null;
    } catch {
      return null;
    }
  });
  // 一度通った合言葉は、このブラウザに覚えておき、次から最初から入れておく(デモの合言葉。利用者のパスワードは覚えない)
  const [passphrase, setPassphrase] = useState(() => {
    try {
      return localStorage.getItem(PASSPHRASE_KEY) ?? '';
    } catch {
      return '';
    }
  });
  // 誤りは、押した側(パスワードの欄か、クイックログインか)の近くに出す
  const [via, setVia] = useState<'password' | 'quick'>('password');
  useEffect(() => {
    void ctx.api.demoUsers().then((users) => {
      setDemo(users);
      try {
        localStorage.setItem(USERS_KEY, JSON.stringify(users));
      } catch {
        // 覚えられなければ、次も読み込みを待つだけ
      }
    });
  }, [ctx]);
  const login = useAction(async (u: string, p: string | null) => {
    setVia(p === null ? 'quick' : 'password');
    const r = p === null ? await ctx.api.demoLogin(u, passphrase) : await ctx.api.login(u, p);
    if (p === null) {
      try {
        localStorage.setItem(PASSPHRASE_KEY, passphrase);
      } catch {
        // 覚えられない(プライベートウィンドウなど)ときは、次に入れ直すだけ
      }
    }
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
        <InlineError error={via === 'password' ? login.error : null} />
        <button type="submit" className="btn primary" disabled={login.busy}>
          {login.busy ? 'Signing in' : 'Sign in'}
        </button>
      </form>
      {demo && demo.length > 0 && (
        <DemoUsers
          users={demo}
          synthetic={ctx.fixtures}
          passphrase={passphrase}
          setPassphrase={setPassphrase}
          busy={login.busy}
          error={via === 'quick' ? login.error : null}
          onPick={(u) => void login.run(u, null)}
        />
      )}
    </main>
  );
}

type DemoUser = { user_id: string; display_name: string; roles: string[] };

const FLOW_ROLES = ['ra_analyst', 'approver_ops', 'approver_finance', 'care_agent'];

function DemoUsers({
  users,
  synthetic,
  passphrase,
  setPassphrase,
  busy,
  error,
  onPick,
}: {
  users: DemoUser[];
  synthetic: boolean;
  passphrase: string;
  setPassphrase: (v: string) => void;
  busy: boolean;
  error: unknown;
  onPick: (userId: string) => void;
}) {
  // 合言葉が空のうちは選べない(押しても 422 になるだけ)
  const ready = passphrase.trim() !== '' && !busy;
  const inFlow = (u: DemoUser) => u.roles.length === 1 && FLOW_ROLES.includes(u.roles[0]!);
  const flow = users.filter(inFlow);
  const others = users.filter((u) => !inFlow(u));
  const pick = (u: DemoUser) => (
    <li key={u.user_id}>
      <button type="button" className="btn quiet" disabled={!ready} onClick={() => onPick(u.user_id)}>
        <span className="mono">{u.user_id}</span>
        <span className="dim small">{u.roles.join(', ')}</span>
      </button>
    </li>
  );
  return (
    <section className="fixture-users" aria-label="Demo users">
      <p className="tag">{synthetic ? 'Synthetic data' : 'Quick sign-in'}</p>
      <label className="inline passphrase">
        Passphrase
        <input type="password" value={passphrase} onChange={(e) => setPassphrase(e.target.value)} autoComplete="off" spellCheck={false} />
      </label>
      <InlineError error={error} />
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
