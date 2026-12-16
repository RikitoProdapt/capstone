import { describe, expect, it } from 'vitest';
import type { Adjustment, Incident, Me } from '../src/api/types';
import { normalizeAdjustment, normalizeCitation, normalizeEvidence, normalizeImpact, normalizeIncident, normalizeMetrics, normalizeReply } from '../src/api/endpoints';
import { citeChipLabel, splitAnswer } from '../src/components/bits';
import { formatAmount, formatDuration, formatShare, formatSignedAmount, formatTime, since } from '../src/lib/format';
import { approveGate, canReverse, myLimit, deviation, orderIncidents, outsidePast, requiredApprovals, statusTimeline, visibleViews } from '../src/lib/logic';

const inc = (id: string, over: number, under: number, subs: number, first = '2026-12-14T06:00:00Z'): Incident => ({
  incident_id: id,
  status: 'open',
  title: id,
  signature: [],
  opened_at: first,
  first_alarm_at: first,
  updated_at: first,
  alarm_count: 1,
  causes: [],
  impact: { subscribers: subs, amount_over: over, amount_under: under, estimated: true, by_circle: [], measured: null, estimate: null },
  confirmed_cause: null,
  confirmed_by: null,
  merged_into: null,
  assigned_to: null,
  assigned_at: null,
  closure: null,
});

describe('金額と時刻の整形', () => {
  it('金額は小数2桁、3桁区切り', () => {
    expect(formatAmount(4107000)).toBe('₹4,107,000.00');
    expect(formatAmount(0.5)).toBe('₹0.50');
    expect(formatAmount(-199)).toBe('−₹199.00');
    expect(formatAmount(null)).toBe('—');
    expect(formatAmount(NaN)).toBe('—');
  });
  it('差は符号つき', () => {
    expect(formatSignedAmount(199)).toBe('+₹199.00');
    expect(formatSignedAmount(-12.3)).toBe('−₹12.30');
    expect(formatSignedAmount(0)).toBe('₹0.00');
  });
  it('経過', () => {
    expect(formatDuration(42)).toBe('42s');
    expect(formatDuration(600)).toBe('10m');
    expect(formatDuration(3 * 3600 + 12 * 60)).toBe('3h 12m');
    expect(formatDuration(7200)).toBe('2h');
    expect(formatDuration(3 * 86400)).toBe('3d');
    expect(formatDuration(null)).toBe('—');
    expect(since('2026-12-14T06:00:00Z', new Date('2026-12-14T06:05:30Z'))).toBe('5m');
    expect(since('x')).toBe('—');
  });
  it('時刻は UTC', () => {
    expect(formatTime('2026-12-14T06:05:00Z')).toBe('12-14 06:05');
    expect(formatTime('2026-12-14T06:05:00+05:30')).toBe('12-14 00:35');
    expect(formatTime(null)).toBe('—');
  });
  it('割合', () => {
    expect(formatShare(0.81)).toBe('81%');
    expect(formatShare(0.0002)).toBe('<0.1%'); // 0 でない小さな率は 0.0% と出さない
    expect(formatShare(-0.07)).toBe('-7.0%');
  });
});

describe('インシデントの並び', () => {
  it('金額(取りすぎ+取り漏れ)→ 加入者数 → 早い順', () => {
    const list = [inc('a', 100, 0, 5), inc('b', 0, 900, 1), inc('c', 50, 50, 9), inc('d', 100, 0, 5, '2026-12-14T05:00:00Z')];
    expect(orderIncidents(list).map((i) => i.incident_id)).toEqual(['b', 'c', 'd', 'a']);
  });
  it('元の配列を変えない', () => {
    const list = [inc('a', 1, 0, 1), inc('b', 2, 0, 1)];
    orderIncidents(list);
    expect(list[0]!.incident_id).toBe('a');
  });
});

describe('程度側の表', () => {
  it('離れ方: z の大きさ。過去が一定でいまだけ違えば一番上。物差しが無ければ一番下', () => {
    expect(deviation({ past: [1, 2], z: -3 })).toBe(3);
    expect(deviation({ past: [5, 5], z: null, beyond: true })).toBe(Infinity);
    expect(deviation({ past: [5] })).toBe(-1);
    expect(deviation(undefined)).toBe(-1);
  });
  it('過去の範囲の外かどうか', () => {
    const y = { past: [0, 20], min: 0, max: 20, median: 10 };
    expect(outsidePast(21, y)).toBe('above');
    expect(outsidePast(-1, y)).toBe('below');
    expect(outsidePast(20, y)).toBeNull();
    expect(outsidePast(null, y)).toBeNull();
    expect(outsidePast(30, { past: [1] })).toBeNull();
  });
});

describe('上限', () => {
  const lim = (role: string, action: 'propose' | 'approve', per: number | null, total: number | null) => ({ role, action, kind: 'credit' as const, scope: 'bulk' as const, max_per_subscriber: per, max_total: total });
  const me = (roles: Me['roles'], limits: Me['limits']): Me => ({ user_id: 'u', display_name: 'u', roles, entitlements: [], circle: null, channel: null, limits });
  it('どれか1つの役割に収まればよい。null は上限なし。読めていなければ止めない', () => {
    expect(myLimit(me(['approver_ops'], []), 'approve', 'credit', 'bulk')).toBeUndefined();
    expect(myLimit(me(['approver_ops'], [lim('approver_finance', 'approve', 1, 1)]), 'approve', 'credit', 'bulk')).toBeNull();
    expect(myLimit(me(['approver_ops', 'approver_finance'], [lim('approver_ops', 'approve', 100, 1000), lim('approver_finance', 'approve', null, 500)]), 'approve', 'credit', 'bulk')).toEqual({ per: null, total: 1000 });
  });
  it('上限を超える承認は押せない', () => {
    const a = { ...normalizeAdjustment({ adjustment_id: 'x', kind: 'credit', scope: 'bulk', requested_by: 'analyst01', status: 'proposed', total_amount: 4_107_000 }) };
    const g = approveGate(a, { ...me(['approver_finance'], [lim('approver_finance', 'approve', null, 3_000_000)]), user_id: 'fin01' });
    expect(g.allowed).toBe(false);
    expect(g.reason).toContain('Over your approval limit');
  });
});

describe('承認', () => {
  const me = (user_id: string, ...roles: Me['roles']): Me => ({ user_id, display_name: user_id, roles, entitlements: [], circle: null, channel: null, limits: [] });
  const adj = (over: Partial<Adjustment> = {}): Adjustment => ({
    ...normalizeAdjustment({ adjustment_id: 'x', kind: 'credit', scope: 'bulk', requested_by: 'analyst01', status: 'proposed' }),
    ...over,
  });
  const ok = (approver: string, role: string) => ({ approver, role, decision: 'approved' as const, comment: '', decided_at: '' });

  it('一括の補償と巻き戻しは運用と財務の2人、それ以外は承認者のどちらか1人', () => {
    expect(requiredApprovals('credit', 'bulk')).toEqual(['approver_ops', 'approver_finance']);
    expect(requiredApprovals('tariff_rollback', 'single')).toEqual(['approver_ops', 'approver_finance']);
    expect(requiredApprovals('credit', 'single')).toEqual(['approver_ops|approver_finance']);
    expect(requiredApprovals('settlement_hold', 'single')).toEqual(['approver_ops|approver_finance']);
    expect(adj().required_approvals).toEqual(['approver_ops', 'approver_finance']);
  });
  it('残っている承認(サーバーが返さないときは承認の記録から求める)', () => {
    const raw = { adjustment_id: 'x', kind: 'credit', scope: 'bulk', requested_by: 'a', status: 'proposed', approvals: [ok('ops01', 'approver_ops')] };
    expect(normalizeAdjustment(raw).missing_approvals).toEqual(['approver_finance']);
    expect(normalizeAdjustment({ ...raw, missing_approvals: [] }).missing_approvals).toEqual([]);
    expect(normalizeAdjustment({ ...raw, scope: 'single', approvals: [] }).missing_approvals).toEqual(['approver_ops|approver_finance']);
  });
  it('提案した本人は承認できない(役割があっても)', () => {
    const g = approveGate(adj({ requested_by: 'ops01' }), me('ops01', 'approver_ops'));
    expect(g.allowed).toBe(false);
    expect(g.reason).toBe('You proposed this');
  });
  it('残りの役割を持つ人だけが承認できる', () => {
    const a = adj({ approvals: [ok('ops01', 'approver_ops')], missing_approvals: ['approver_finance'] });
    expect(approveGate(a, me('fin01', 'approver_finance')).allowed).toBe(true);
    expect(approveGate(a, me('ops02', 'approver_ops')).allowed).toBe(false);
    expect(approveGate(a, me('ops01', 'approver_ops', 'approver_finance')).allowed).toBe(false); // 同じ人が2回は不可
    expect(approveGate(adj(), me('analyst02', 'ra_analyst')).allowed).toBe(false);
    expect(approveGate(adj({ status: 'executed' }), me('fin01', 'approver_finance')).allowed).toBe(false);
    // 単発は、運用でも財務でも、どちらか1人でよい
    const single = normalizeAdjustment({ adjustment_id: 'y', kind: 'credit', scope: 'single', requested_by: 'care07', status: 'proposed' });
    expect(approveGate(single, me('fin01', 'approver_finance')).allowed).toBe(true);
    expect(approveGate(single, me('ops01', 'approver_ops')).allowed).toBe(true);
  });
  it('取り消しは実行後だけ', () => {
    expect(canReverse(adj({ status: 'reconciled' }), me('ops01', 'approver_ops'))).toBe(true);
    expect(canReverse(adj({ status: 'proposed' }), me('ops01', 'approver_ops'))).toBe(false);
    expect(canReverse(adj({ status: 'executed' }), me('ops01', 'approver_ops'))).toBe(false);
    expect(canReverse(adj({ status: 'reconciled', kind: 'settlement_hold' }), me('ops01', 'approver_ops'))).toBe(true); // 保留の取り消しは、止めた精算を解くこと(P7)
    expect(canReverse(adj({ status: 'reconciled', reversal_requested: true }), me('ops01', 'approver_ops'))).toBe(false);
    expect(canReverse(adj({ status: 'executed' }), me('a', 'ra_analyst'))).toBe(false);
  });
  it('進み具合', () => {
    expect(statusTimeline('proposed').map((s) => s.state)).toEqual(['current', 'todo', 'todo', 'todo']);
    expect(statusTimeline('executed').map((s) => s.state)).toEqual(['done', 'done', 'current', 'todo']);
    expect(statusTimeline('rejected').map((s) => s.key)).toEqual(['proposed', 'rejected']);
    expect(statusTimeline('reversed').at(-1)).toEqual({ key: 'reversed', state: 'current' });
    expect(statusTimeline('reconciled').map((s) => s.state)).toEqual(['done', 'done', 'done', 'done']);
  });
  it('役割ごとの画面', () => {
    expect(visibleViews(me('p', 'partner_agent'))).toEqual(['bill']);
    expect(visibleViews(me('s', 'security_admin'))).toEqual(['ops', 'live', 'audit']);
    expect(visibleViews(me('a', 'ra_analyst'))).toEqual(['incidents', 'ranking', 'bill', 'search', 'tariffs', 'approvals', 'ops', 'live']);
    expect(visibleViews(me('f', 'approver_finance'))).toEqual(['incidents', 'tariffs', 'approvals', 'ops', 'live']);
    expect(visibleViews(me('n'))).toEqual([]);
  });
});

describe('応答の読み取り(サーバーの形)', () => {
  it('引用: 文書は出典、記録は ID をチップに出す', () => {
    const doc = normalizeCitation({ id: 'doc:T-007_v4:3.1', type: 'tariff_clause', label: '条項の見出し', source_ref: 'T-007_v4.pdf p.2 §3.1', doc_id: 'T-007_v4:3.1' });
    expect(doc.kind).toBe('tariff_clause');
    expect(citeChipLabel(doc)).toBe('T-007_v4.pdf p.2 §3.1');
    const rec = normalizeCitation({ id: 'usage:FXREC-1', type: 'usage_record', label: '利用記録 FXREC-1' });
    expect(rec.ref_id).toBe('FXREC-1');
    expect(citeChipLabel(rec)).toBe('FXREC-1');
  });
  it('答えの [cite:ID] は根拠の番号になり、対応の無い印は ID ごと落とす', () => {
    const cs = [normalizeCitation({ id: 'finding:F-1', type: 'finding', label: 'x' }), normalizeCitation({ id: 'doc:a:b', type: 'tariff_clause', label: 'y' })];
    expect(splitAnswer('A [cite:doc:a:b]。B [cite:finding:F-1] [cite:nope:1] C', cs)).toEqual(['A', 2, '。B', 1, ' C']);
    expect(splitAnswer('引用なし', cs)).toEqual(['引用なし']);
  });
  it('影響: 数えた分と見積もりを分けて持つ。文字列の金額も数にする', () => {
    const im = normalizeImpact({ subscribers: 10, amount_under: '12.50', estimated: true, by_circle: [{ circle: 'CIRCLE07', subscribers: 3, amount_over: '1.5' }], measured: { subscribers: 4 }, estimate: { amount_over: '2', missing_records: 9 } });
    expect(im.estimate?.amount_over).toBe(2);
    expect(im.amount_under).toBe(12.5);
    expect(im.by_circle).toEqual([{ circle: 'CIRCLE07', subscribers: 3, amount_over: 1.5, amount_under: 0 }]);
    expect(im.measured?.subscribers).toBe(4);
    expect(im.estimate?.missing_records).toBe(9);
    expect(normalizeImpact(null)).toEqual({ subscribers: 0, amount_over: 0, amount_under: 0, estimated: false, by_circle: [], measured: null, estimate: null });
  });
  it('インシデントの一覧は top_cause から最有力の原因を作る', () => {
    const i = normalizeIncident({ incident_id: 'I', top_cause: { cause: 'tariff', score: 0.8 }, impact: {} });
    expect(i.causes).toEqual([{ cause: 'tariff', score: 0.8, evidence: [] }]);
    expect(normalizeIncident({ incident_id: 'I', top_cause: null }).causes).toEqual([]);
  });
  it('根拠: 原因の形と是正の形の両方を読む', () => {
    expect(normalizeEvidence({ kind: 'tariff_change', strength: 0.9, text: 'x', alarm_ids: ['a', 'b'] })).toEqual({ text: 'x', ref_type: 'tariff_change', ref_id: null, strength: 0.9, alarm_count: 2 });
    expect(normalizeEvidence({ type: 'finding', ref: 'F-1', note: '' })).toMatchObject({ text: 'F-1', ref_type: 'finding', ref_id: 'F-1' });
  });
  it('copilot の答え: answer、縮退、控えた、止めた、trace id', () => {
    const r = normalizeReply({ answer: 'a', degraded: true, degraded_reason: 'llm_unavailable', abstained: true, tool_calls: [{ name: 't', status: 'ok' }], citations: [] }, 'abc');
    expect(r).toMatchObject({ content: 'a', degraded: true, degraded_reason: 'llm_unavailable', abstained: true, blocked: false, trace_id: 'abc' });
    expect(r.tool_calls).toEqual([{ name: 't', status: 'ok' }]);
  });
  it('運用の指標: 欠けていても落ちない', () => {
    const m = normalizeMetrics({ revenue: { revenue_at_risk: { undercharged: 5 } }, pipeline: [{ component: 'loader', lag_seconds: null }] });
    expect(m.revenue.revenue_at_risk.undercharged).toBe(5);
    expect(m.pipeline[0]).toMatchObject({ component: 'loader', lag_seconds: null, error_rate: 0 });
    expect(m.llm.last_24h.calls).toBe(0);
  });
});

describe('ライブの時刻', () => {
  it('今日の出来事は時刻だけ、過去の日の出来事(過去の分の取り込み)は日付も付ける', async () => {
    const { clock } = await import('../src/views/Live');
    const now = new Date('2026-12-16T10:00:00Z');
    expect(clock('2026-12-16T09:59:42.9Z', now)).toBe('09:59:42.9');
    expect(clock('2026-11-30T04:22:00Z', now)).toBe('11-30 04:22:00.0');
    expect(clock('bad', now)).toBe('');
  });
});
