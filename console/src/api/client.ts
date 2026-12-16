// API を呼ぶ唯一の場所。エラーの扱い、認証トークン、Idempotency-Key をここに集める。
// トークンはメモリだけに持つ(localStorage などに書かない)。console には何も出さない。

export type ApiErrorKind =
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'validation'
  | 'conflict'
  | 'rate_limited'
  | 'unavailable'
  | 'server'
  | 'network';

/** 403 のうち、本人の権限の範囲についての拒否の理由(サーバーが reason を返すものだけ)。 */
const FORBIDDEN_REASON: Record<string, string> = {
  limit_exceeded: 'Over your limit for this adjustment',
  no_limit_for_role: 'Your role cannot do this kind of adjustment',
  self_approval: 'You cannot approve your own request',
  already_approved_by_same_person: 'You already approved this',
  role_already_covered: 'Your role has already approved. It needs the other approver.',
};

/** ログインの口の 401 は、セッション切れではなく入力の誤り。画面に返す文 */
const LOGIN_MESSAGES: Record<string, string> = {
  '/auth/login': 'Wrong user ID or password',
  '/auth/demo-login': 'Wrong passphrase',
};

/** 業務の code ごとの画面の文(サーバーの日本語の文は出さない)。知らない code は種類ごとの文になる。 */
const CODE_MESSAGES: Record<string, string> = {
  illegal_transition: 'Not allowed in its current state. Reload.',
  reversal_in_progress: 'A reversal is already in progress',
  incident_merged: 'The incident was merged into another. Open the merged incident.',
  no_affected_subscribers: 'No affected subscribers to credit',
  too_many_subscribers: 'Too many subscribers for one adjustment',
  unknown_incident: 'Unknown incident',
  unknown_subscriber: 'Unknown subscriber',
  unknown_tariff: 'Unknown tariff',
  unknown_tariff_version: 'Unknown tariff version',
  invalid_proposal: 'Check the proposal',
  adjustment_in_progress: 'Finish or reverse the open adjustments first',
  not_confirmed: 'No confirmed cause to withdraw',
  not_assignable: 'This person cannot own incidents',
  idempotency_key_reused: 'Already submitted with different content. Reload.',
  idempotency_in_progress: 'Already being processed. Wait a moment.',
  too_many_attempts: 'Too many wrong tries. Wait 10 minutes and try again.',
  vault_unavailable: 'Unmasking is unavailable right now',
  no_matching_alarms: 'No open alarms match',
  would_empty_incident: 'Every alarm matches. Nothing would be left.',
  bundling_in_progress: 'Incidents are being regrouped. Try again in a minute.',
  covered_by_bulk_credit: 'A bulk credit already covers this subscriber. Mark it as a separate issue only if it is unrelated.',
};

const MESSAGES: Record<ApiErrorKind, string> = {
  unauthorized: 'Session expired. Sign in again.',
  forbidden: 'Not permitted',
  not_found: 'Not found',
  validation: 'Check the input',
  conflict: 'This changed. Reload.',
  rate_limited: 'Too many requests. Try again shortly.',
  unavailable: 'Unavailable. Try again shortly.',
  server: 'Server error',
  network: 'Server unreachable',
};

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number;
  readonly traceId: string | null;
  /** サーバーが付けた分類(self_approval、illegal_transition など)。 */
  readonly code: string | null;

  constructor(kind: ApiErrorKind, status: number, message?: string, traceId: string | null = null, code: string | null = null) {
    super(message ?? MESSAGES[kind]);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.traceId = traceId;
    this.code = code;
  }
}

export type Transport = (url: string, init: RequestInit) => Promise<Response>;

export interface ClientOptions {
  baseUrl: string;
  transport?: Transport;
  newKey?: () => string;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  /** 配列は同じ名前で繰り返す(?status=closed&status=merged)。 */
  query?: Record<string, string | number | boolean | string[] | null | undefined>;
  body?: unknown;
  /** 同じ操作をやり直すときに同じキーを渡す。渡さなければ書き込みごとに新しく作る。 */
  idempotencyKey?: string;
  signal?: AbortSignal;
}

export function kindForStatus(status: number): ApiErrorKind {
  if (status === 401) return 'unauthorized';
  if (status === 403) return 'forbidden';
  if (status === 404) return 'not_found';
  if (status === 409) return 'conflict';
  if (status === 400 || status === 422) return 'validation';
  if (status === 413) return 'validation';
  if (status === 429) return 'rate_limited';
  if (status === 503) return 'unavailable';
  return 'server';
}

interface ErrorInfo {
  message?: string;
  /** 403 の本人の権限の範囲についての理由(limit_exceeded など)。 */
  reason?: string;
  code?: string;
  traceId?: string;
}

/**
 * エラーの本文から、人に見せる短い文を取り出す。403/404/500 では使わない。
 * サーバーの形は {"error": {"code", "message", "trace_id", "fields": [{"path", "reason"}]}}。入力の値は入っていない。
 */
function errorInfo(body: unknown): ErrorInfo {
  if (!body || typeof body !== 'object') return {};
  const err = (body as Record<string, unknown>).error;
  if (!err || typeof err !== 'object') return {};
  const e = err as Record<string, unknown>;
  // サーバーの文(日本語)は画面に出さない。画面の文は種類ごとに決めた英語にし、入力の誤りだけは項目を添える。
  let message: string | undefined;
  if (Array.isArray(e.fields) && e.fields.length) {
    const parts = e.fields
      .map((f) => {
        if (!f || typeof f !== 'object') return null;
        const o = f as Record<string, unknown>;
        const path = typeof o.path === 'string' ? o.path.replace(/^body\./, '') : '';
        return path ? `${path}(${typeof o.reason === 'string' ? o.reason : 'invalid'})` : null;
      })
      .filter((x): x is string => x !== null);
    if (parts.length) message = `${message ?? MESSAGES.validation}: ${parts.slice(0, 4).join(', ')}`;
  }
  return {
    message,
    reason: typeof e.reason === 'string' ? e.reason : undefined,
    code: typeof e.code === 'string' ? e.code : undefined,
    traceId: typeof e.trace_id === 'string' ? e.trace_id : undefined,
  };
}

export interface WithMeta<T> {
  data: T;
  /** 応答の X-Trace-Id。運用の画面で足跡をたどるのに使う。 */
  traceId: string | null;
}

export class ApiClient {
  private token: string | null = null;
  private readonly baseUrl: string;
  private readonly transport: Transport;
  private readonly newKey: () => string;
  private degradedListeners = new Set<(d: boolean) => void>();
  private reachListeners = new Set<(ok: boolean) => void>();
  /** 401 を受けたときに呼ぶ。ログイン画面へ戻すのに使う。 */
  onUnauthorized: (() => void) | null = null;

  constructor(opts: ClientOptions) {
    this.baseUrl = opts.baseUrl.replace(/\/+$/, '');
    this.transport = opts.transport ?? ((url, init) => fetch(url, init));
    this.newKey = opts.newKey ?? (() => crypto.randomUUID());
  }

  setToken(token: string | null): void {
    this.token = token;
  }

  hasToken(): boolean {
    return this.token !== null;
  }

  /** 応答が縮退モード(degraded: true)だったかどうかを知らせる。 */
  onDegraded(fn: (d: boolean) => void): () => void {
    this.degradedListeners.add(fn);
    return () => this.degradedListeners.delete(fn);
  }

  /** サーバーに届いているかどうかを知らせる。 */
  onReachability(fn: (ok: boolean) => void): () => void {
    this.reachListeners.add(fn);
    return () => this.reachListeners.delete(fn);
  }

  /**
   * 1行1 JSON の流れ(application/x-ndjson)を読む。行ごとに onLine を呼ぶ。流れが終わるか signal で止めると返る。
   * 鍵はヘッダーで送る(EventSource はヘッダーを付けられないので使わない)。
   */
  async stream(path: string, query: Record<string, string | number | undefined>, onLine: (line: unknown) => void, signal: AbortSignal): Promise<void> {
    const url = new URL(this.baseUrl + path, typeof location !== 'undefined' ? location.origin : 'http://localhost');
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== '') url.searchParams.set(k, String(v));
    const headers: Record<string, string> = { Accept: 'application/x-ndjson' };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    let res: Response;
    try {
      res = await this.transport(url.toString(), { method: 'GET', headers, signal });
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') throw e;
      this.reachListeners.forEach((fn) => fn(false));
      throw new ApiError('network', 0);
    }
    this.reachListeners.forEach((fn) => fn(true));
    if (!res.ok || !res.body) {
      if (res.status === 401) {
        this.token = null;
        this.onUnauthorized?.();
      }
      throw new ApiError(kindForStatus(res.status), res.status);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        try {
          onLine(JSON.parse(line));
        } catch {
          // 読めない行は飛ばす(流れ全体は止めない)
        }
      }
    }
  }

  async request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
    return (await this.requestMeta<T>(path, opts)).data;
  }

  async requestMeta<T>(path: string, opts: RequestOptions = {}): Promise<WithMeta<T>> {
    const method = opts.method ?? 'GET';
    const url = new URL(this.baseUrl + path, typeof location !== 'undefined' ? location.origin : 'http://localhost');
    for (const [k, v] of Object.entries(opts.query ?? {})) {
      if (Array.isArray(v)) v.forEach((x) => url.searchParams.append(k, x));
      else if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v));
    }
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    if (method !== 'GET') {
      headers['Idempotency-Key'] = opts.idempotencyKey ?? this.newKey();
      headers['Content-Type'] = 'application/json';
    }

    let res: Response;
    try {
      res = await this.transport(url.toString(), {
        method,
        headers,
        body: method === 'GET' ? undefined : JSON.stringify(opts.body ?? {}),
        signal: opts.signal,
      });
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') throw e;
      this.reachListeners.forEach((fn) => fn(false));
      throw new ApiError('network', 0);
    }
    this.reachListeners.forEach((fn) => fn(true));

    let body: unknown = null;
    if (res.status !== 204) {
      const text = await res.text();
      if (text) {
        try {
          body = JSON.parse(text);
        } catch {
          body = null;
        }
      }
    }

    const headerTrace = res.headers.get('X-Trace-Id');
    if (!res.ok) {
      const kind = kindForStatus(res.status);
      const info = errorInfo(body);
      const traceId = headerTrace ?? info.traceId ?? null;
      const code = info.code ?? null;
      if (kind === 'unauthorized') {
        // ログインの失敗そのものは画面に返す。それ以外の 401 はセッション切れ(役割を外された場合も含む)。
        const signIn = LOGIN_MESSAGES[path];
        if (!signIn) {
          this.token = null;
          this.onUnauthorized?.();
        }
        throw new ApiError(kind, res.status, signIn, traceId, code);
      }
      // 403・404・500 は、対象が在るかどうかや中身を漏らさないために、決まった文だけを出す。
      if (kind === 'forbidden') throw new ApiError(kind, res.status, (info.reason && FORBIDDEN_REASON[info.reason]) || undefined, traceId, code);
      if (kind === 'not_found' || kind === 'server') throw new ApiError(kind, res.status, undefined, traceId, code);
      throw new ApiError(kind, res.status, (code && CODE_MESSAGES[code]) ?? info.message, traceId, code);
    }

    if (body && typeof body === 'object' && 'degraded' in body) {
      const d = (body as { degraded?: unknown }).degraded === true;
      this.degradedListeners.forEach((fn) => fn(d));
    }
    return { data: body as T, traceId: headerTrace };
  }
}

export function messageFor(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return 'Something went wrong';
}
