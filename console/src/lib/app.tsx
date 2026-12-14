// 画面全体で共有するもの: API、ログイン中のユーザー、ハッシュによる画面の切り替え、読み込みの状態。
import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { ApiClient, type Transport } from '../api/client';
import { makeApi, type Api } from '../api/endpoints';
import type { Me } from '../api/types';

export interface AppCtx {
  client: ApiClient;
  api: Api;
  fixtures: boolean;
  fixtureUsers: { user_id: string; roles: string[] }[];
}

export async function boot(): Promise<AppCtx> {
  // 合成データは開発サーバーのときだけ読み込む。本番のビルドには入らない(条件がビルド時に false になり、読み込みごと消える)。
  let transport: Transport | undefined;
  let fixtureUsers: AppCtx['fixtureUsers'] = [];
  if (import.meta.env.DEV && import.meta.env.VITE_FIXTURES === '1') {
    const fx = await import('../api/fixtures');
    transport = fx.fixtureTransport;
    fixtureUsers = fx.FIXTURE_USERS;
  }
  const fixtures = transport !== undefined;
  const client = new ApiClient({
    baseUrl: import.meta.env.VITE_API_BASE || 'http://localhost:8080/api/v1',
    transport,
  });
  return { client, api: makeApi(client), fixtures, fixtureUsers };
}

interface Session {
  ctx: AppCtx;
  me: Me;
  logout: () => void;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error('SessionContext がありません');
  return s;
}
export const useApi = (): Api => useSession().ctx.api;

// ---- 画面の切り替え(#/incidents/ID?x=1) ----
export interface Route {
  parts: string[];
  query: URLSearchParams;
}

function parseHash(): Route {
  const raw = location.hash.replace(/^#\/?/, '');
  const [p = '', q = ''] = raw.split('?');
  return { parts: p.split('/').filter(Boolean).map(decodeURIComponent), query: new URLSearchParams(q) };
}

let cached: { hash: string; route: Route } | null = null;
function snapshot(): Route {
  if (!cached || cached.hash !== location.hash) cached = { hash: location.hash, route: parseHash() };
  return cached.route;
}
function subscribe(fn: () => void): () => void {
  window.addEventListener('hashchange', fn);
  return () => window.removeEventListener('hashchange', fn);
}
export const useRoute = (): Route => useSyncExternalStore(subscribe, snapshot);
export const href = (...parts: string[]): string => '#/' + parts.map(encodeURIComponent).join('/');
export function navigate(to: string): void {
  location.hash = to;
}

// ---- 読み込み ----
export interface AsyncState<T> {
  data: T | undefined;
  error: unknown;
  loading: boolean;
  reload: () => void;
}

/** 読み込み。deps が変わると前の要求を取り消す。pollMs を渡すと、その間隔で読み直す(表示は消さない)。 */
export function useAsync<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[], pollMs?: number): AsyncState<T> {
  const [state, setState] = useState<{ data: T | undefined; error: unknown; loading: boolean }>({
    data: undefined,
    error: null,
    loading: true,
  });
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const depKey = JSON.stringify(deps);
  const firstForKey = useRef('');

  useEffect(() => {
    const ac = new AbortController();
    const fresh = firstForKey.current !== depKey;
    firstForKey.current = depKey;
    if (fresh) setState({ data: undefined, error: null, loading: true });
    fnRef.current(ac.signal).then(
      (data) => !ac.signal.aborted && setState({ data, error: null, loading: false }),
      (error: unknown) => {
        if (ac.signal.aborted) return;
        // 読み直しの失敗では、前に見えていた内容を残す。
        setState((s) => ({ data: s.data, error, loading: false }));
      },
    );
    return () => ac.abort();
  }, [depKey, tick]);

  useEffect(() => {
    if (!pollMs) return;
    const id = setInterval(() => {
      if (!document.hidden) setTick((t) => t + 1);
    }, pollMs);
    return () => clearInterval(id);
  }, [pollMs]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}

/** 書き込み1回分の状態。 */
export function useAction<A extends unknown[]>(fn: (...args: A) => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (...args: A): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      await fn(...args);
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run, clear: () => setError(null) };
}
