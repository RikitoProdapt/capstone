// 表示用の整形。金額はインドルピー、時刻は UTC のまま出す(記録と突き合わせやすいように)。

const amountFmt = new Intl.NumberFormat('ja-JP', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const intFmt = new Intl.NumberFormat('ja-JP', { maximumFractionDigits: 0 });
const numFmt = new Intl.NumberFormat('ja-JP', { maximumFractionDigits: 2 });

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
  return `${Math.abs(p) >= 10 ? p.toFixed(0) : p.toFixed(1)}%`;
}

export function formatScore(v: number): string {
  return Number.isFinite(v) ? v.toFixed(2) : '—';
}

/** 経過。秒 → 「3時間12分」。 */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—';
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}秒`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}分`;
  const h = Math.floor(m / 60);
  if (h < 48) return m % 60 ? `${h}時間${m % 60}分` : `${h}時間`;
  return `${Math.floor(h / 24)}日`;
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

const UNIT_LABEL: Record<string, string> = { sec: '秒', second: '秒', seconds: '秒', kb: 'KB', KB: 'KB', count: '件', event: '件' };
export function formatQuantity(q: number, unit: string): string {
  return `${numFmt.format(q)} ${UNIT_LABEL[unit] ?? unit}`;
}

export const CAUSE_LABEL: Record<string, string> = { tariff: '料金', mediation: '中継', partner: '相手先', fraud: '不正' };
export const causeLabel = (c: string): string => CAUSE_LABEL[c] ?? c;

export const COLUMN_LABEL: Record<string, string> = {
  service: 'サービス',
  rating_group: '課金区分',
  circle: 'サークル',
  cell_cluster: 'セル群',
  tariff_id: 'タリフ',
  ne_token: '装置',
  partner_id: '相手先',
  format: '形式',
  source_file: 'ファイル',
  all: '全体',
  stream: '流れ',
  channel: 'チャネル',
  level: 'レベル',
  ne_level: '装置 × レベル',
  event: 'イベント',
  component: '部品',
};
export const columnLabel = (c: string): string => COLUMN_LABEL[c] ?? c;

export const MEASURE_LABEL: Record<string, string> = {
  quantity: '量',
  amount: '金額',
  records: '件数',
  subscribers: '加入者数',
  lag_seconds: '届くまでの時間(秒)',
  files: 'ファイル数(届き始めた)',
  completed: 'ファイル数(締めの行まで届いた)',
  declared_records: '締めの行が申告した件数',
  transfer_seconds: '作られてから届くまで(秒)',
  recharges: '件数',
  events: '件数',
  lines: '行数',
  record_count: '記録の件数',
  settled_amount: '精算額',
};
export const WATCH_LABEL: Record<string, string> = {
  usage: '利用記録',
  files: 'ファイルの到着',
  recharge: 'チャージ',
  log: 'ログ',
  settlement: '精算',
};
export const watchLabel = (w: string): string => WATCH_LABEL[w] ?? w;

export const BASIS_LABEL: Record<string, string> = { day: '前の日', week: '前の週の同じ曜日' };
export const basisLabel = (b: string): string => BASIS_LABEL[b] ?? b;

export const measureLabel = (m: string): string => MEASURE_LABEL[m] ?? m;

export const CONTROL_LABEL: Record<string, string> = {
  UNRATED_USAGE: '未課金の利用',
  RATING_MISMATCH: '料金の不一致',
  INVALID_ZERO_RATING: '不当な0円課金',
  DUPLICATE_CHARGE: '二重課金',
  RECHARGE_ARITHMETIC: 'チャージの計算違い',
  BALANCE_CONTINUITY: '残高の不連続',
  FILE_SEQUENCE_GAP: 'ファイル連番の飛び',
  FILE_COUNT_MISMATCH: 'ファイル件数の不一致',
  MEDIATION_IN_OUT_DIFF: '中継の入出力差',
  SETTLEMENT_MISMATCH: '精算の不一致',
  PARSE_REJECT: '解釈できない行',
};
export const controlLabel = (c: string): string => CONTROL_LABEL[c] ?? c;

export const STATUS_LABEL: Record<string, string> = {
  proposed: '提案',
  approved: '承認',
  rejected: '却下',
  executed: '実行',
  reconciled: '照合済み',
  reversed: '取り消し',
  open: '対応中',
  confirmed: '原因確定',
  mitigated: '是正済み',
  closed: '終了',
  merged: '統合',
};
export const statusLabel = (s: string): string => STATUS_LABEL[s] ?? s;

/** 状態の札の色の意味(DESIGN.md の「色は汎用の意味だけ」)。済んだものは ok、人の手が要るものは attn、ほかは無彩色。 */
const STATUS_TONE: Record<string, 'ok' | 'attn'> = {
  reconciled: 'ok',
  confirmed: 'ok',
  mitigated: 'ok',
  closed: 'ok',
  failed: 'attn',
  needs_attention: 'attn',
};
export const statusTag = (s: string): string => `tag${STATUS_TONE[s] ? ` ${STATUS_TONE[s]}` : ''}`;

export const KIND_LABEL: Record<string, string> = {
  credit: '残高の補償',
  tariff_rollback: '料金設定の巻き戻し',
  settlement_hold: '精算の保留',
};
export const kindLabel = (k: string): string => KIND_LABEL[k] ?? k;
