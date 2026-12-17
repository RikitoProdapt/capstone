// 画面の判断のうち、純粋な計算で済むもの。テストはここを直接確かめる。
import type { Adjustment, AdjustmentKind, DegreeYardstick, Incident, Me, Role } from '../api/types';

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

/** 過去と比べた離れ方の大きさ(並べ替えと棒の長さに使う)。過去が全部同じでいまだけ違えば Infinity。 */
export function deviation(y: DegreeYardstick | undefined): number {
  if (!y) return -1;
  if (y.beyond) return Infinity;
  return typeof y.z === 'number' ? Math.abs(y.z) : -1;
}

/** いまが過去の範囲(最小〜最大)の上か下か。範囲の中、または過去が足りなければ null。 */
export function outsidePast(now: number | null, y: DegreeYardstick | undefined): 'above' | 'below' | null {
  if (now === null || !y || y.min === undefined || y.max === undefined) return null;
  if (now > y.max) return 'above';
  if (now < y.min) return 'below';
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

export interface MyLimit {
  /** null は上限なし。 */
  per: number | null;
  total: number | null;
}

/**
 * 自分の上限(サーバーの adjust._check_limit と同じ: どれか1つの役割の行に収まれば通る)。
 * 上限を読めていない(me.limits が空)ときは undefined で、画面では止めない。行が無い種類は null(できない)。
 */
export function myLimit(me: Me, action: 'propose' | 'approve', kind: AdjustmentKind, scope: 'single' | 'bulk'): MyLimit | null | undefined {
  if (!me.limits.length) return undefined;
  const rows = me.limits.filter((l) => l.action === action && l.kind === kind && l.scope === scope && me.roles.includes(l.role as Role));
  if (!rows.length) return null;
  const pick = (xs: (number | null)[]) => (xs.some((x) => x === null) ? null : Math.max(...(xs as number[])));
  return { per: pick(rows.map((r) => r.max_per_subscriber)), total: pick(rows.map((r) => r.max_total)) };
}

/** このユーザーがこの提案を承認・却下できるか。最終の判定はサーバーが行う。 */
export function approveGate(a: Adjustment, me: Me): ApproveGate {
  if (a.status !== 'proposed') return { allowed: false, reason: null };
  if (a.requested_by === me.user_id) return { allowed: false, reason: 'You proposed this' };
  if (a.approvals.some((x) => x.approver === me.user_id)) return { allowed: false, reason: 'You already decided' };
  if (!a.missing_approvals.some((r) => satisfies(r, me.roles)))
    return { allowed: false, reason: `Waiting for ${a.missing_approvals.map(roleLabel).join(', ')}` };
  if (a.kind === 'credit') {
    const lim = myLimit(me, 'approve', a.kind, a.scope);
    if (lim === null) return { allowed: false, reason: 'Your role cannot approve this kind of adjustment' };
    if (lim && lim.total !== null && a.total_amount > lim.total)
      return { allowed: false, reason: `Over your approval limit (₹${lim.total.toLocaleString('en-US')} total)` };
  }
  return { allowed: true, reason: null };
}

const APPROVERS = ['approver_ops', 'approver_finance'];

/** 取り消しを依頼できるか(サーバーの adjustment.reverse と同じ: 分析担当・不正調査・承認者)。 */
export function canReverse(a: Adjustment, me: Me): boolean {
  // サーバーの adjust.request_reversal と同じ: 照合済み、または一部だけ実行できた補償(実行できた分)
  // 精算の保留の取り消しは、止めた精算を解くこと(P7)
  const reversible =
    a.status === 'reconciled' ||
    (a.status === 'executed' && a.kind === 'credit' && a.item_states.done > 0) ||
    (a.status === 'executed' && a.kind === 'settlement_hold');
  return (
    reversible &&
    !a.reversal_requested &&
    me.roles.some((r) => r === 'ra_analyst' || r === 'fraud_investigator' || APPROVERS.includes(r))
  );
}

/** 取り消しの依頼を承認・却下できるか。依頼した本人はできない。最終の判定はサーバーが行う。 */
export function reversalGate(a: Adjustment, me: Me): ApproveGate {
  const r = a.reversal;
  if (!r || r.state !== 'requested') return { allowed: false, reason: null };
  if (!me.roles.some((x) => APPROVERS.includes(x))) return { allowed: false, reason: null };
  if (r.requested_by === me.user_id) return { allowed: false, reason: 'You requested this reversal' };
  if (r.approvals.some((x) => x.approver === me.user_id)) return { allowed: false, reason: 'You already decided' };
  if (r.missing_approvals.length && !r.missing_approvals.some((m) => satisfies(m, me.roles)))
    return { allowed: false, reason: `Waiting for ${r.missing_approvals.map(roleLabel).join(', ')}` };
  return { allowed: true, reason: null };
}

/** 失敗・要確認の実行をやり直せるか(承認の役割だけ。取り消しの依頼がある間はできない)。 */
export function canRetry(a: Adjustment, me: Me): boolean {
  // サーバーの adjust.retry と同じ: approved か executed で、失敗した対象か保留の対象か要確認の印があるとき
  const stuck = a.needs_attention || a.item_states.failed > 0 || a.item_states.held > 0;
  return stuck && !a.reversal && (a.status === 'approved' || a.status === 'executed') && me.roles.some((r) => APPROVERS.includes(r));
}

/** 人の手を待っているか(承認待ち、実行中、失敗、要確認、取り消しの依頼)。 */
export function awaitsPeople(a: Adjustment): boolean {
  return (
    a.status === 'proposed' ||
    a.status === 'approved' ||
    a.status === 'failed' ||
    a.needs_attention ||
    a.reversal?.state === 'requested'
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
    // 最後の段(照合済み)まで来たら、それも済み
    state: reversed || i < idx || (i === idx && key === 'reconciled') ? 'done' : i === idx ? 'current' : 'todo',
  }));
  if (reversed) steps.push({ key: 'reversed', state: 'current' });
  return steps;
}

export const ROLE_LABELS: Record<string, string> = {
  ra_analyst: 'RA analyst',
  care_agent: 'Care agent',
  partner_agent: 'Partner agent',
  retail_agent: 'Retail agent',
  fraud_investigator: 'Fraud investigator',
  approver_ops: 'Ops approver',
  approver_finance: 'Finance approver',
  security_admin: 'Security admin',
};
export const roleLabel = (r: string): string =>
  r
    .split('|')
    .map((x) => ROLE_LABELS[x] ?? x)
    .join(' or ');

export type ViewKey = 'incidents' | 'ranking' | 'bill' | 'search' | 'tariffs' | 'approvals' | 'ops' | 'live' | 'audit';

// サーバーの権限の表(racopilot.auth.policy.PERMISSIONS)に合わせてある。
const VIEW_ROLES: Record<ViewKey, Role[]> = {
  incidents: ['ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance'], // incident.read
  ranking: ['ra_analyst', 'fraud_investigator'], // degree.read
  bill: ['care_agent', 'ra_analyst', 'fraud_investigator', 'partner_agent', 'retail_agent'], // subscriber.bill / subscriber.recharge
  search: ['ra_analyst', 'fraud_investigator', 'care_agent'], // search.read
  tariffs: ['ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance', 'care_agent'], // tariff.read
  approvals: ['ra_analyst', 'care_agent', 'fraud_investigator', 'approver_ops', 'approver_finance'], // adjustment.read
  ops: ['ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance', 'security_admin'], // ops.metrics
  live: ['ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance', 'security_admin'], // ops.metrics(流れを見る)
  audit: ['security_admin'], // audit.read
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
