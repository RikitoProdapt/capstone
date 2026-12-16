import { describe, expect, it, vi } from 'vitest';
import { ApiClient, ApiError, kindForStatus, type Transport } from '../src/api/client';

function client(respond: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: { url: string; init: RequestInit }[] = [];
  const transport: Transport = async (url, init) => {
    calls.push({ url, init });
    return respond(url, init);
  };
  let n = 0;
  const c = new ApiClient({ baseUrl: 'http://api.test/api/v1/', transport, newKey: () => `key-${++n}` });
  return { c, calls };
}
const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });
const headersOf = (init: RequestInit) => init.headers as Record<string, string>;

describe('Idempotency-Key', () => {
  it('書き込みには毎回新しいキーを付ける', async () => {
    const { c, calls } = client(() => json(200, {}));
    await c.request('/adjustments', { method: 'POST', body: { a: 1 } });
    await c.request('/adjustments', { method: 'POST', body: { a: 1 } });
    expect(headersOf(calls[0]!.init)['Idempotency-Key']).toBe('key-1');
    expect(headersOf(calls[1]!.init)['Idempotency-Key']).toBe('key-2');
    expect(calls[0]!.init.body).toBe('{"a":1}');
  });
  it('読み取りには付けない', async () => {
    const { c, calls } = client(() => json(200, []));
    await c.request('/incidents');
    expect(headersOf(calls[0]!.init)['Idempotency-Key']).toBeUndefined();
    expect(calls[0]!.init.body).toBeUndefined();
  });
  it('やり直しでは渡されたキーを使う', async () => {
    const { c, calls } = client(() => json(200, {}));
    await c.request('/x', { method: 'POST', idempotencyKey: 'same-key-1' });
    expect(headersOf(calls[0]!.init)['Idempotency-Key']).toBe('same-key-1');
  });
  it('既定のキーは UUID', async () => {
    const calls: RequestInit[] = [];
    const c = new ApiClient({ baseUrl: 'http://api.test', transport: async (_u, init) => (calls.push(init), json(200, {})) });
    await c.request('/x', { method: 'POST' });
    expect(headersOf(calls[0]!)['Idempotency-Key']).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  });
});

describe('要求の組み立て', () => {
  it('トークンを Authorization に載せ、URL には載せない', async () => {
    const { c, calls } = client(() => json(200, {}));
    c.setToken('tok-abc');
    await c.request('/me');
    expect(headersOf(calls[0]!.init).Authorization).toBe('Bearer tok-abc');
    expect(calls[0]!.url).toBe('http://api.test/api/v1/me');
  });
  it('空の問い合わせ項目は送らない', async () => {
    const { c, calls } = client(() => json(200, {}));
    await c.request('/audit', { query: { event: '', limit: 50, x: undefined, y: null } });
    expect(calls[0]!.url).toBe('http://api.test/api/v1/audit?limit=50');
  });
});

describe('エラーの対応づけ', () => {
  it.each([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [404, 'not_found'],
    [409, 'conflict'],
    [400, 'validation'],
    [422, 'validation'],
    [429, 'rate_limited'],
    [500, 'server'],
    [503, 'unavailable'],
  ])('%i → %s', (status, kind) => {
    expect(kindForStatus(status)).toBe(kind);
  });

  it('401 でトークンを捨て、ログインへ戻す合図を出す', async () => {
    const { c } = client(() => json(401, { detail: 'expired' }));
    const on = vi.fn();
    c.onUnauthorized = on;
    c.setToken('t');
    await expect(c.request('/incidents')).rejects.toMatchObject({ kind: 'unauthorized', status: 401 });
    expect(on).toHaveBeenCalledOnce();
    expect(c.hasToken()).toBe(false);
  });
  it('ログインの失敗は合図を出さず、画面に返す', async () => {
    const { c } = client(() => json(401, { detail: 'bad' }));
    const on = vi.fn();
    c.onUnauthorized = on;
    await expect(c.request('/auth/login', { method: 'POST', body: {} })).rejects.toMatchObject({ kind: 'unauthorized' });
    expect(on).not.toHaveBeenCalled();
  });
  it('クイックログインの合言葉の誤りも、合図を出さず「Wrong passphrase」で画面に返す', async () => {
    const { c, calls } = client(() => json(401, { error: { code: 'invalid_credentials', message: '合言葉が違う' } }));
    let signalled = false;
    c.onUnauthorized = () => (signalled = true);
    const err = await c.request('/auth/demo-login', { method: 'POST', body: { user_id: 'a', passphrase: 'x' } }).catch((e: unknown) => e as ApiError);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe('Wrong passphrase');
    expect(signalled).toBe(false);
    expect(calls.length).toBe(1);
  });
  it('合言葉の間違いが続いた 429 は、待つ時間を言う', async () => {
    const { c } = client(() => json(429, { error: { code: 'too_many_attempts', message: '…' } }));
    const err = await c.request('/auth/demo-login', { method: 'POST', body: { user_id: 'a', passphrase: 'x' } }).catch((e: unknown) => e as ApiError);
    expect(err.message).toBe('Too many wrong tries. Wait 10 minutes and try again.');
  });
  it('403 はサーバーの詳細を出さず、決まった文だけにする', async () => {
    const { c } = client(() => json(403, { error: { code: 'forbidden', message: 'subscriber 98XX-CIRCLE03-SUB_X belongs to CIRCLE03' } }, { 'X-Trace-Id': 'tr-1' }));
    const e = (await c.request('/subscribers/x/bill').catch((x: unknown) => x)) as ApiError;
    expect(e).toBeInstanceOf(ApiError);
    expect(e.kind).toBe('forbidden');
    expect(e.message).toBe('Not permitted');
    expect(e.message).not.toContain('CIRCLE03');
    expect(e.traceId).toBe('tr-1');
  });
  it('404 も対象の中身を出さない', async () => {
    const { c } = client(() => json(404, { detail: 'incident INC-9 not found' }));
    const e = (await c.request('/incidents/INC-9').catch((x: unknown) => x)) as ApiError;
    expect(e.message).toBe('Not found');
  });
  it('検証エラーは、決まった文と、だめだった項目を出す(サーバーの日本語の文は出さない)', async () => {
    const { c } = client(() => json(422, { error: { code: 'validation_error', message: '入力の形か範囲が正しくない', trace_id: 't', fields: [{ path: 'body.reason', reason: 'string_too_short' }] } }));
    const e = (await c.request('/unmask', { method: 'POST' }).catch((x: unknown) => x)) as ApiError;
    expect(e.kind).toBe('validation');
    expect(e.code).toBe('validation_error');
    expect(e.message).toBe('Check the input: reason(string_too_short)');
    expect(e.traceId).toBe('t');
  });
  it('409 は決まった文と、業務の code を返す', async () => {
    const { c } = client(() => json(409, { error: { code: 'illegal_transition', message: 'rejected の是正は承認できない' } }));
    const e = (await c.request('/adjustments/x/approve', { method: 'POST' }).catch((x: unknown) => x)) as ApiError;
    expect(e).toMatchObject({ kind: 'conflict', code: 'illegal_transition', message: 'Not allowed in its current state. Reload.' });
  });
  it('503 は unavailable', async () => {
    const { c } = client(() => json(503, { error: { code: 'vault_unavailable', message: '保管庫につながっていない' } }));
    await expect(c.request('/unmask', { method: 'POST' })).rejects.toMatchObject({ kind: 'unavailable', code: 'vault_unavailable', message: 'Unmasking is unavailable right now' });
  });
  it('応答の trace id を返す', async () => {
    const { c } = client(() => json(200, { answer: 'x' }, { 'X-Trace-Id': 'abc' }));
    expect(await c.requestMeta('/a', { method: 'POST' })).toEqual({ data: { answer: 'x' }, traceId: 'abc' });
  });
  it('500 は中身を出さない', async () => {
    const { c } = client(() => json(500, { detail: 'Traceback …' }));
    const e = (await c.request('/x').catch((x: unknown) => x)) as ApiError;
    expect(e.message).toBe('Server error');
  });
  it('届かないときは network。届いているかどうかを知らせる', async () => {
    const { c } = client(() => {
      throw new TypeError('Failed to fetch');
    });
    const reach = vi.fn();
    c.onReachability(reach);
    await expect(c.request('/x')).rejects.toMatchObject({ kind: 'network', status: 0 });
    expect(reach).toHaveBeenCalledWith(false);
  });
});

describe('縮退モード', () => {
  it('応答の degraded を知らせる', async () => {
    let degraded = true;
    const { c } = client(() => json(200, { answer: 'x', degraded }));
    const seen: boolean[] = [];
    c.onDegraded((d) => seen.push(d));
    await c.request('/a', { method: 'POST' });
    degraded = false;
    await c.request('/a', { method: 'POST' });
    expect(seen).toEqual([true, false]);
  });
  it('204 は null を返す', async () => {
    const { c } = client(() => new Response(null, { status: 204 }));
    expect(await c.request('/auth/logout', { method: 'POST' })).toBeNull();
  });
});
