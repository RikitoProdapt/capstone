// 画面の判断のうち、純粋な計算で済むもの。テストはここを直接確かめる。
import type { Adjustment, AdjustmentKind, Incident, Me, RankingEntry, Role } from '../api/types';

/** 影響の大きい順。金額(取りすぎ+取り漏れ)→ 加入者数 → 最初のアラームが早い順。 */
export function orderIncidents(list: readonly Incident[]): Incident[] {
  const size = (i: Incident) => Math.abs(i.impact.amount_over) + Math.abs(i.impact.amount_under);
  return [...list].sort(
    (a, b) =>
      size(b) - size(a) ||
      b.impact.subscribers - a.impact.subscribers ||
      a.first_alarm_at.localeCompare(b.first_alarm_at) ||
      a.incident_id.localeCompare(b.incident_id),
  );
}

export interface RankingGroup {
  measure: string;
  entries: RankingEntry[];
  /** 棒の長さを決める分母。グループ内の |差| の最大。 */
  maxAbsDiff: number;
}

/** 測るものごとにまとめ、全体の差に占める割合の大きい順に並べる。 */
export function groupRanking(entries: readonly RankingEntry[]): RankingGroup[] {
  const map = new Map<string, RankingEntry[]>();
  for (const e of entries) {
    const g = map.get(e.measure);
    if (g) g.push(e);
    else map.set(e.measure, [e]);
  }
  return [...map.entries()].map(([measure, es]) => {
    const sorted = [...es].sort((a, b) => Math.abs(b.share) - Math.abs(a.share) || Math.abs(b.diff) - Math.abs(a.diff));
    return { measure, entries: sorted, maxAbsDiff: sorted.reduce((m, e) => Math.max(m, Math.abs(e.diff)), 0) };
  });
}

/** その場所自身の過去の範囲(最小〜最大)の上か下か。範囲の中なら null。 */
export function outsideOwnRange(e: Pick<RankingEntry, 'now' | 'usual_min' | 'usual_max'>): 'above' | 'below' | null {
  if (e.now > e.usual_max) return 'above';
  if (e.now < e.usual_min) return 'below';
  return null;
}

const ANY_APPROVER = 'approver_ops|approver_finance';

/**
 * そろえる承認(サーバーの adjust.required_roles と同じ規則)。
 * 一括の補償と料金の巻き戻しは運用と財務の2人。それ以外は、承認の役割のどちらか1人("a|b" と書く)。
 */
export function requiredApprovals(kind: AdjustmentKind, scope: 'single' | 'bulk'): string[] {
  return kind === 'tariff_rollback' || (kind === 'credit' && scope === 'bulk') ? ['approver_ops', 'approver_finance'] : [ANY_APPROVER];
}

/** "a|b" の形の承認を、この役割で満たせるか。 */
export const satisfies = (required: string, roles: readonly string[]): boolean => required.split('|').some((r) => roles.includes(r));

export interface ApproveGate {
  allowed: boolean;
  /** 押せないときの説明。押せるときは null。 */
  reason: string | null;
}

/** このユーザーがこの提案を承認・却下できるか。最終の判定はサーバーが行う。 */
export function approveGate(a: Adjustment, me: Me): ApproveGate {
  if (a.status !== 'proposed') return { allowed: false, reason: null };
  if (a.requested_by === me.user_id) return { allowed: false, reason: '自分で出した提案は承認できません。別の承認者に回ります。' };
  if (a.approvals.some((x) => x.approver === me.user_id)) return { allowed: false, reason: 'この提案にはすでに判断を出しています。' };
  if (!a.missing_approvals.some((r) => satisfies(r, me.roles)))
    return { allowed: false, reason: `残りの承認は ${a.missing_approvals.map(roleLabel).join('・')} が行います。` };
  return { allowed: true, reason: null };
}

export function canReverse(a: Adjustment, me: Me): boolean {
  return (
    a.status === 'reconciled' &&
    a.kind !== 'settlement_hold' &&
    !a.reversal_requested &&
    me.roles.some((r) => r === 'approver_ops' || r === 'approver_finance')
  );
}

const STATUS_FLOW = ['proposed', 'approved', 'executed', 'reconciled'] as const;

export interface TimelineStep {
  key: string;
  state: 'done' | 'current' | 'todo';
}

/** 提案から照合までの進み具合。却下・取り消しは枝として末尾に付く。 */
export function statusTimeline(status: Adjustment['status']): TimelineStep[] {
  if (status === 'rejected') return [{ key: 'proposed', state: 'done' }, { key: 'rejected', state: 'current' }];
  const reversed = status === 'reversed';
  const idx = reversed ? STATUS_FLOW.length - 1 : STATUS_FLOW.indexOf(status as (typeof STATUS_FLOW)[number]);
  const steps: TimelineStep[] = STATUS_FLOW.map((key, i) => ({
    key,
    state: reversed || i < idx ? 'done' : i === idx ? 'current' : 'todo',
  }));
  if (reversed) steps.push({ key: 'reversed', state: 'current' });
  return steps;
}

export const ROLE_LABELS: Record<string, string> = {
  ra_analyst: '収益保証アナリスト',
  care_agent: 'お客様対応',
  partner_agent: 'パートナー窓口',
  retail_agent: '販売店窓口',
  fraud_investigator: '不正調査',
  approver_ops: '運用の承認者',
  approver_finance: '財務の承認者',
  security_admin: 'セキュリティ管理',
};
export const roleLabel = (r: string): string =>
  r
    .split('|')
    .map((x) => ROLE_LABELS[x] ?? x)
    .join(' または ');

export type ViewKey = 'incidents' | 'ranking' | 'bill' | 'search' | 'approvals' | 'copilot' | 'ops';

// サーバーの権限の表(racopilot.auth.policy.PERMISSIONS)に合わせてある。
const VIEW_ROLES: Record<ViewKey, Role[]> = {
  incidents: ['ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance'], // incident.read
  ranking: ['ra_analyst', 'fraud_investigator'], // ranking.read
  bill: ['care_agent', 'ra_analyst', 'fraud_investigator', 'partner_agent', 'retail_agent'], // subscriber.bill / subscriber.recharge
  search: ['ra_analyst', 'fraud_investigator', 'care_agent'], // search.read
  approvals: ['ra_analyst', 'care_agent', 'fraud_investigator', 'approver_ops', 'approver_finance'], // adjustment.read
  copilot: ['ra_analyst', 'care_agent', 'fraud_investigator', 'partner_agent', 'retail_agent'], // copilot.*
  ops: ['ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance', 'security_admin'], // ops.metrics / audit.read
};

/** 役割に応じて出す画面。隠すのは案内のためで、守るのはサーバー。 */
export function visibleViews(me: Me): ViewKey[] {
  return (Object.keys(VIEW_ROLES) as ViewKey[]).filter((v) => VIEW_ROLES[v].some((r) => me.roles.includes(r)));
}

export const hasRole = (me: Me, ...roles: Role[]): boolean => roles.some((r) => me.roles.includes(r));
export const canUnmask = (me: Me): boolean => me.entitlements.includes('unmask');

/** 加入者の請求(利用・検査結果を含む)を見られるか。partner / retail はチャージの状況だけ。 */
export const seesFullBill = (me: Me): boolean => hasRole(me, 'ra_analyst', 'fraud_investigator', 'care_agent');

/** サーバーと同じ形の加入者トークン(HMAC の先頭を BASE32 にした 12 文字)。 */
export const SUB_TOKEN_RE = /^\d{2}XX-CIRCLE\d{2}-SUB_[A-Z2-7]{12}$/;
