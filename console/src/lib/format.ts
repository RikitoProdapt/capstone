// 表示用の整形。金額はインドルピー、時刻は UTC のまま出す(記録と突き合わせやすいように)。

const amountFmt = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const intFmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
const numFmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });

/** 金額。常に小数2桁。null は「—」。 */
export function formatAmount(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  const sign = v < 0 ? '−' : '';
  return `${sign}₹${amountFmt.format(Math.abs(v))}`;
}

/** 符号つきの金額。差を示すときに使う。 */
export function formatSignedAmount(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  if (v === 0) return '₹0.00';
  return `${v > 0 ? '+' : '−'}₹${amountFmt.format(Math.abs(v))}`;
}

export function formatCount(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return intFmt.format(v);
}

export function formatNumber(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return numFmt.format(v);
}

export function formatSigned(v: number): string {
  if (v === 0) return '0';
  return `${v > 0 ? '+' : '−'}${numFmt.format(Math.abs(v))}`;
}

/** 割合(0.42 → 42%)。 */
export function formatShare(v: number): string {
  if (!Number.isFinite(v)) return '—';
  const p = v * 100;
  // 0 でない小さな率を 0.0% と出さない(件数と食い違って読める)
  if (p > 0 && p < 0.1) return '<0.1%';
  return `${Math.abs(p) >= 10 ? p.toFixed(0) : p.toFixed(1)}%`;
}

export function formatScore(v: number): string {
  return Number.isFinite(v) ? v.toFixed(2) : '—';
}

/** Elapsed time: seconds → "3h 12m". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—';
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 48) return m % 60 ? `${h}h ${m % 60}m` : `${h}h`;
  return `${Math.floor(h / 24)}d`;
}

export function since(iso: string, now: Date = new Date()): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '—';
  return formatDuration((now.getTime() - t) / 1000);
}

/** UTC の「12-14 06:05」。 */
export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const p = (n: number) => String(n).padStart(2, '0');
  return `${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
}

export function formatUsd(v: number): string {
  return `$${v.toFixed(v < 10 ? 4 : 2)}`;
}

const UNIT_LABEL: Record<string, string> = { sec: 's', second: 's', seconds: 's', kb: 'KB', KB: 'KB', count: '', event: '' };
export function formatQuantity(q: number, unit: string): string {
  // データ量は KB のまま出さず、読みやすい単位に上げる(1,024 KB = 1 MB)
  if (unit === 'KB' || unit === 'kb') {
    if (q >= 1024 * 1024) return `${(q / 1024 / 1024).toFixed(2)} GB`;
    if (q >= 1024) return `${(q / 1024).toFixed(1)} MB`;
  }
  const u = UNIT_LABEL[unit] ?? unit;
  return u ? `${numFmt.format(q)} ${u}` : numFmt.format(q);
}

export const CAUSE_LABEL: Record<string, string> = { tariff: 'Tariff', mediation: 'Mediation', partner: 'Partner', fraud: 'Fraud' };
export const causeLabel = (c: string): string => CAUSE_LABEL[c] ?? c;

export const COLUMN_LABEL: Record<string, string> = {
  service: 'Service',
  rating_group: 'Rating group',
  circle: 'Circle',
  cell_cluster: 'Cell cluster',
  tariff_id: 'Tariff',
  ne_token: 'Network element',
  partner_id: 'Partner',
  format: 'Format',
  source_file: 'File',
  all: 'All',
  stream: 'Stream',
  channel: 'Channel',
  level: 'Level',
  ne_level: 'Element × level',
  event: 'Event',
  component: 'Component',
};
export const columnLabel = (c: string): string => COLUMN_LABEL[c] ?? c;

export const MEASURE_LABEL: Record<string, string> = {
  quantity: 'Volume',
  amount: 'Amount',
  records: 'Records',
  subscribers: 'Subscribers',
  lag_seconds: 'Arrival delay (s)',
  files: 'Files started',
  completed: 'Files closed',
  declared_records: 'Declared records',
  transfer_seconds: 'Transfer time (s)',
  recharges: 'Recharges',
  events: 'Events',
  lines: 'Lines',
  record_count: 'Records',
  settled_amount: 'Settled amount',
};
export const WATCH_LABEL: Record<string, string> = {
  usage: 'Usage',
  files: 'File arrivals',
  recharge: 'Recharges',
  log: 'Logs',
  settlement: 'Settlements',
};
export const watchLabel = (w: string): string => WATCH_LABEL[w] ?? w;

export const BASIS_LABEL: Record<string, string> = { day: 'Day before', week: 'Week before' };
export const basisLabel = (b: string): string => BASIS_LABEL[b] ?? b;

export const measureLabel = (m: string): string => MEASURE_LABEL[m] ?? m;

export const CONTROL_LABEL: Record<string, string> = {
  UNRATED_USAGE: 'Unrated usage',
  RATING_MISMATCH: 'Rating mismatch',
  INVALID_ZERO_RATING: 'Invalid zero rating',
  DUPLICATE_CHARGE: 'Duplicate charge',
  RECHARGE_ARITHMETIC: 'Recharge arithmetic',
  BALANCE_CONTINUITY: 'Balance discontinuity',
  FILE_SEQUENCE_GAP: 'File sequence gap',
  FILE_COUNT_MISMATCH: 'File count mismatch',
  MEDIATION_IN_OUT_DIFF: 'Mediation in/out gap',
  SETTLEMENT_MISMATCH: 'Settlement mismatch',
  PARSE_REJECT: 'Unparseable line',
};
export const controlLabel = (c: string): string => CONTROL_LABEL[c] ?? c;

export const STATUS_LABEL: Record<string, string> = {
  proposed: 'Proposed',
  approved: 'Approved',
  rejected: 'Rejected',
  executed: 'Executed',
  reconciled: 'Reconciled',
  reversed: 'Reversed',
  failed: 'Failed',
  needs_attention: 'Needs attention',
  open: 'Active',
  confirmed: 'Cause confirmed',
  mitigated: 'Mitigated',
  cleared: 'Cleared',
  closed: 'Closed',
  merged: 'Merged',
};
export const statusLabel = (s: string): string => STATUS_LABEL[s] ?? s;

/** Status tag colour (DESIGN.md): done → ok, needs a person → attn, in progress → active (main colour), otherwise neutral. */
const STATUS_TONE: Record<string, 'ok' | 'attn' | 'active'> = {
  proposed: 'active',
  approved: 'active',
  executed: 'active', // 照合が済むまでは進行中
  reconciled: 'ok',
  confirmed: 'ok',
  mitigated: 'ok',
  closed: 'ok',
  rejected: 'attn',
  failed: 'attn',
  needs_attention: 'attn',
};
export const statusTag = (s: string): string => `tag${STATUS_TONE[s] ? ` ${STATUS_TONE[s]}` : ''}`;

export const KIND_LABEL: Record<string, string> = {
  credit: 'Balance credit',
  tariff_rollback: 'Tariff rollback',
  settlement_hold: 'Settlement hold',
};
export const kindLabel = (k: string): string => KIND_LABEL[k] ?? k;

/** 是正が何をするかを一文で。内部の値(amount_mode=fixed など)は出さない。承認の画面とインシデントの詳細で同じ言い方。 */
/** 是正の対象を、加入者のトークン(等幅で出す)と残りの文に分けて。 */
export function adjustmentTargetParts(a: { kind: string; scope: string; params: Record<string, unknown> }): { token?: string; text: string } {
  const t = adjustmentTarget(a);
  const tok = a.scope === 'single' && typeof a.params.sub_token === 'string' ? a.params.sub_token : '';
  return tok && t.startsWith(`${tok} · `) ? { token: tok, text: t.slice(tok.length + 3) } : { text: t };
}

export function adjustmentTarget(a: { kind: string; scope: string; params: Record<string, unknown> }): string {
  const p = a.params;
  const str = (k: string) => (typeof p[k] === 'string' || typeof p[k] === 'number' ? String(p[k]) : '');
  if (a.kind === 'tariff_rollback') return `${str('tariff_id')} → ${str('to_version')}`;
  if (a.kind === 'settlement_hold') return `${str('partner_id')} · usage ${str('usage_date')}`;
  const single = a.scope === 'single' && str('sub_token');
  const fixed = p.amount_mode === 'fixed' && typeof p.amount === 'number' ? formatAmount(p.amount) : '';
  if (single) return `${str('sub_token')} · ${fixed || 'refund the overcharge'}`;
  return fixed ? `${fixed} each` : 'Refund each overcharge';
}

/** 閉じた・統合したインシデントの、終わった時刻(閉じた記録が無ければ最後の更新)。続いている件は null。 */
export function incidentEnd(i: { status: string; updated_at: string; closure?: { closed_at: string } | null }): string | null {
  if (i.status !== 'closed' && i.status !== 'merged') return null;
  return i.closure?.closed_at ?? i.updated_at;
}

/** 始まりから終わり(無ければ今)までの時間。 */
export function openFor(from: string, to: string | null): string {
  return formatDuration(((to ? Date.parse(to) : Date.now()) - Date.parse(from)) / 1000);
}

/** インシデントの段階(一覧のタブと同じ言葉)。原因の確定は段階ではないので、別の札で出す。 */
export function incidentPhase(status: string): { label: string; tag: string } {
  if (status === 'mitigated') return { label: 'Mitigated', tag: 'tag ok' };
  if (status === 'closed') return { label: 'Closed', tag: 'tag ok' };
  if (status === 'merged') return { label: 'Merged', tag: 'tag' };
  return { label: 'Active', tag: 'tag' };
}

/** 是正のいちばん手のかかる状態(止まった実行 > 取り消しの依頼 > 進み具合)。承認・詳細・運用で同じ言葉と色。 */
export function adjustmentState(a: { status: string; needs_attention?: boolean; reversal?: { state: string } | null }): { label: string; tag: string } {
  if (a.needs_attention) return { label: 'Needs attention', tag: 'tag attn' };
  if (a.status === 'failed') return { label: 'Failed', tag: 'tag attn' };
  if (a.reversal?.state === 'requested') return { label: 'Reversal requested', tag: 'tag warn' };
  return { label: statusLabel(a.status), tag: statusTag(a.status) };
}
