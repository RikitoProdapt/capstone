import { describe, expect, it } from 'vitest';
import type { Adjustment, Incident, Me, RankingEntry } from '../src/api/types';
import { normalizeAdjustment, normalizeCitation, normalizeEvidence, normalizeImpact, normalizeIncident, normalizeMetrics, normalizeReply } from '../src/api/endpoints';
import { citeChipLabel, splitAnswer } from '../src/components/bits';
import { formatAmount, formatDuration, formatShare, formatSignedAmount, formatTime, since } from '../src/lib/format';
import { approveGate, canReverse, groupRanking, orderIncidents, outsideOwnRange, requiredApprovals, statusTimeline, visibleViews } from '../src/lib/logic';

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
    expect(formatDuration(42)).toBe('42秒');
    expect(formatDuration(600)).toBe('10分');
    expect(formatDuration(3 * 3600 + 12 * 60)).toBe('3時間12分');
    expect(formatDuration(7200)).toBe('2時間');
    expect(formatDuration(3 * 86400)).toBe('3日');
    expect(formatDuration(null)).toBe('—');
    expect(since('2026-12-14T06:00:00Z', new Date('2026-12-14T06:05:30Z'))).toBe('5分');
    expect(since('x')).toBe('—');
  });
  it('時刻は UTC', () => {
    expect(formatTime('2026-12-14T06:05:00Z')).toBe('12-14 06:05');
    expect(formatTime('2026-12-14T06:05:00+05:30')).toBe('12-14 00:35');
    expect(formatTime(null)).toBe('—');
  });
  it('割合', () => {
    expect(formatShare(0.81)).toBe('81%');
    expect(formatShare(0.0002)).toBe('0.0%');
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

describe('順位表', () => {
  const e = (measure: string, value: string, diff: number, share: number, now = 10, min = 0, max = 20): RankingEntry => ({
    measure,
    column: 'circle',
    value,
    now,
    usual_median: now - diff,
    usual_min: min,
    usual_max: max,
    diff,
    share,
    out_of_range: now > max || now < min,
  });
  it('測るものごとにまとめ、割合の大きい順に並べる(負の差も大きさで比べる)', () => {
    const g = groupRanking([e('count', 'x', 5, 0.1), e('amount', 'y', 9, 0.3), e('count', 'z', -40, -0.8)]);
    expect(g.map((x) => x.measure)).toEqual(['count', 'amount']);
    expect(g[0]!.entries.map((x) => x.value)).toEqual(['z', 'x']);
    expect(g[0]!.maxAbsDiff).toBe(40);
  });
  it('自身の過去の範囲の外かどうか', () => {
    expect(outsideOwnRange({ now: 21, usual_min: 0, usual_max: 20 })).toBe('above');
    expect(outsideOwnRange({ now: -1, usual_min: 0, usual_max: 20 })).toBe('below');
    expect(outsideOwnRange({ now: 20, usual_min: 0, usual_max: 20 })).toBeNull();
  });
});

describe('承認', () => {
  const me = (user_id: string, ...roles: Me['roles']): Me => ({ user_id, display_name: user_id, roles, entitlements: [], circle: null, channel: null });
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
    expect(g.reason).toContain('自分で出した提案');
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
    expect(canReverse(adj({ status: 'reconciled', kind: 'settlement_hold' }), me('ops01', 'approver_ops'))).toBe(false);
    expect(canReverse(adj({ status: 'reconciled', reversal_requested: true }), me('ops01', 'approver_ops'))).toBe(false);
    expect(canReverse(adj({ status: 'executed' }), me('a', 'ra_analyst'))).toBe(false);
  });
  it('進み具合', () => {
    expect(statusTimeline('proposed').map((s) => s.state)).toEqual(['current', 'todo', 'todo', 'todo']);
    expect(statusTimeline('executed').map((s) => s.state)).toEqual(['done', 'done', 'current', 'todo']);
    expect(statusTimeline('rejected').map((s) => s.key)).toEqual(['proposed', 'rejected']);
    expect(statusTimeline('reversed').at(-1)).toEqual({ key: 'reversed', state: 'current' });
  });
  it('役割ごとの画面', () => {
    expect(visibleViews(me('p', 'partner_agent'))).toEqual(['bill', 'copilot']);
    expect(visibleViews(me('s', 'security_admin'))).toEqual(['ops']);
    expect(visibleViews(me('a', 'ra_analyst'))).toEqual(['incidents', 'ranking', 'bill', 'search', 'approvals', 'copilot', 'ops']);
    expect(visibleViews(me('f', 'approver_finance'))).toEqual(['incidents', 'approvals', 'ops']);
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
    const im = normalizeImpact({ subscribers: 10, amount_under: '12.50', estimated: true, by_circle: [{ circle: 'CIRCLE07', subscribers: 3, amount_over: '1.5' }], measured: { subscribers: 4 }, estimate: { subscribers: 6, missing_records: 9 } });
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
