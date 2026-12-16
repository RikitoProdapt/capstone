// 画面が使う型。サーバー(services/src/racopilot/api/routes.py)の応答を endpoints.ts の normalize* に通した後の形。
// 金額は小数2桁の数値、時刻は UTC の ISO 8601。

export type Role =
  | 'ra_analyst'
  | 'care_agent'
  | 'partner_agent'
  | 'retail_agent'
  | 'fraud_investigator'
  | 'approver_ops'
  | 'approver_finance'
  | 'security_admin';

export interface Me {
  user_id: string;
  display_name: string;
  roles: Role[];
  entitlements: string[];
  circle: string | null;
  channel: string | null;
  /** 自分の役割の是正の上限(GET /me だけ)。null はその軸に上限なし。行が無い種類は提案・承認できない。 */
  limits: Limit[];
}

export interface Limit {
  role: string;
  action: 'propose' | 'approve';
  kind: AdjustmentKind;
  scope: 'single' | 'bulk';
  max_per_subscriber: number | null;
  max_total: number | null;
}

export interface LoginResponse {
  token: string;
  user: Me;
}

export interface DimPair {
  column: string;
  value: string;
}

/** 原因の4分類。確定した原因は自由な文字列もありうる。 */
export type CauseKind = 'tariff' | 'mediation' | 'partner' | 'fraud';

/** 根拠1件。インシデントの原因では {kind, strength, text, alarm_ids}、是正では {type, ref, note}。 */
export interface Evidence {
  text: string;
  ref_type: string | null;
  ref_id: string | null;
  strength: number | null;
  alarm_count: number;
}

export interface RankedCause {
  cause: string;
  score: number;
  evidence: Evidence[];
}

export interface CircleImpact {
  circle: string;
  subscribers: number;
  amount_over: number;
  amount_under: number;
}

export interface Impact {
  subscribers: number;
  amount_over: number;
  amount_under: number;
  /** true のとき、金額に見積もり(精算の行の差額のうち、届いていない記録の分)が含まれる。加入者数は数えた分だけ。 */
  estimated: boolean;
  by_circle: CircleImpact[];
  /** 検査結果から数えた分。 */
  measured: { subscribers: number; amount_over: number; amount_under: number; findings: number } | null;
  /** 見積もりの分。estimated のときだけ。 */
  estimate: { amount_under: number; amount_over: number; missing_records: number; basis: string } | null;
}

export type IncidentStatus = 'open' | 'confirmed' | 'mitigated' | 'closed' | 'merged';

export interface Incident {
  incident_id: string;
  status: IncidentStatus;
  title: string;
  signature: DimPair[];
  opened_at: string;
  first_alarm_at: string;
  updated_at: string;
  alarm_count: number;
  /** 一覧では最有力の1件だけ(根拠なし)。詳細では全件。 */
  causes: RankedCause[];
  impact: Impact;
  confirmed_cause: string | null;
  confirmed_by: string | null;
  /** 一覧のとき: その件の是正の要約。 */
  remediation?: Remediation | null;
  /** status=merged のとき、統合先のインシデント。 */
  merged_into: string | null;
  /** 担当(目印。権限は変えない)。 */
  assigned_to: string | null;
  assigned_at: string | null;
  /** 閉じたときだけ。resolution はサーバーが決める(是正済みから閉じたら remediated、それ以外は no_action)。 */
  closure: { closed_at: string; closed_by: string; resolution: string; note: string } | null;
}

export interface Alarm {
  alarm_id: string;
  control: string;
  dims: Record<string, string | null>;
  bucket_start: string;
  count: number;
  amount_over: number;
  amount_under: number;
  subscribers: number;
  first_event_time: string | null;
  last_event_time: string | null;
  first_detected_at: string;
  updated_at: string;
  status: 'open' | 'cleared';
  sample_refs: string[];
}

export interface LinkedAdjustment {
  adjustment_id: string;
  kind: AdjustmentKind;
  scope: 'single' | 'bulk';
  status: AdjustmentStatus;
  subscriber_count: number;
  total_amount: number;
  requested_by: string;
  created_at: string;
}

export interface IncidentDetail extends Incident {
  alarms: Alarm[];
  adjustments: LinkedAdjustment[];
  /** 不正調査のメモ。権限のない人には項目ごと無い(undefined)。 */
  restricted_notes?: string | null;
  /** 原因の確定で結び付けた苦情の数(ADR 0012)。 */
  complaints: ComplaintCounts;
}

/** インシデントに結び付いた苦情の数。related はdispute-triage-agentがこの障害の苦情と判定したもの(状態ごとの内訳つき)。 */
export interface ComplaintCounts {
  related: number;
  by_status: { cause_confirmed: number; credited: number; withdrawn: number };
  /** 判定待ち(確定の直後に増え、数十秒で related か unrelated に移る)。 */
  pending: number;
  /** 同じ加入者の、別の用件の苦情。 */
  unrelated: number;
  /** 本文に外に出せない値があり、人が見るもの。 */
  needs_review: number;
}

/** 加入者の苦情のうち、確定した原因のインシデントに結び付いたもの。別の用件と判定したものは入らない。 */
export interface BillComplaint {
  complaint_id: string;
  incident_id: string;
  cause: string;
  status: 'cause_confirmed' | 'credited' | 'withdrawn';
  /** true: この障害の苦情、null: 判定待ち。 */
  related: boolean | null;
  related_reason: string | null;
  updated_at: string;
  received_on: string | null;
}

export interface AffectedSubscriber {
  sub_token: string;
  circle: string | null;
  amount_over: number;
  amount_under: number;
  findings: number;
}

/** GET /incidents/{id}/impact */
export interface ImpactView {
  stored: Impact;
  /** いま記録から数え直した値。数えられないときは null。 */
  live: Impact | null;
  affected_total: number;
  top_subscribers: AffectedSubscriber[];
  computed_at: string | null;
}

/** 程度側の物差し1つ(比べ方1つ)。過去が2回未満なら past だけ。 */
export interface DegreeYardstick {
  past: number[];
  median?: number;
  min?: number;
  max?: number;
  /** 過去の中央からの離れ方 ÷ 過去のばらつき。過去が全部同じ値で、いまだけ違うときは null。 */
  z?: number | null;
  /** 過去のうち、いまより小さいものの割合。 */
  pct?: number;
  ratio?: number | null;
  /** 過去が全部同じ値なのに、いまだけ違う。 */
  beyond?: boolean;
}

export interface DegreeRow {
  value: string;
  now: number | null;
  bases: Record<string, DegreeYardstick>;
}

export interface DegreeTable {
  watch: string;
  measure: string;
  axis: string;
  /** 軸の値の数(rows は上位だけ)。 */
  values: number;
  rows: DegreeRow[];
}

export interface DegreeTables {
  end: string;
  as_of: string;
  width_seconds: number;
  bases: string[];
  rank_by: string;
  periods: Record<string, Record<string, number>>;
  tables: DegreeTable[];
}

export interface DegreeQuery {
  end?: string;
  width_minutes: number;
  as_of?: string;
  watch?: string;
  rank_by?: string;
  limit?: number;
}

export interface TariffChange {
  change_id: string;
  tariff_id: string;
  tariff_name: string | null;
  kind: 'document' | 'config_release' | 'rollback';
  version: string;
  changed_at: string;
  source: string;
  detail: Record<string, unknown>;
}

export interface UsageLine {
  record_id: string;
  service: string;
  rating_group: string;
  unit: string;
  start_time: string;
  quantity: number;
  tariff_id: string;
  rated_amount: number | null;
  cell_cluster: string | null;
}

export interface RechargeLine {
  recharge_id: string;
  channel: string;
  amount: number;
  balance_before: number;
  balance_after: number;
  ts: string;
}

export interface FindingLine {
  finding_id: string;
  control: string;
  ref_type: string;
  ref_id: string;
  event_time: string;
  expected: number | null;
  actual: number | null;
  delta: number | null;
}

export interface UsageSummaryLine {
  service: string;
  rating_group: string;
  tariff_id: string;
  unit: string;
  count: number;
  quantity: number;
  amount: number;
  unrated: number;
}

export interface BillTotals {
  usage_records: number;
  charged_amount: number;
  recharge_count: number;
  recharged_amount: number;
  findings: number;
  overcharged: number;
  undercharged: number;
}

/** GET /subscribers/{sub_token}/bill。recharges_only は /recharges から作った場合(partner / retail)。 */
export interface Bill {
  sub_token: string;
  circle: string | null;
  period: { from: string; to: string } | null;
  totals: BillTotals | null;
  usage_summary: UsageSummaryLine[];
  usage: UsageLine[];
  usage_truncated: boolean;
  recharges: RechargeLine[];
  findings: FindingLine[];
  recharges_only: boolean;
  /** この加入者への補償(単発も一括も、新しい順)。チャージだけの窓口には無い。 */
  credits?: BillCredit[];
  /** この加入者の苦情のうち、原因の確定したインシデントに結び付いたもの。 */
  complaints: BillComplaint[];
}

/** 請求の credits の1行。理由や根拠は入らない(お客様対応はインシデントを読めない)。 */
export interface BillCredit {
  adjustment_id: string;
  scope: 'single' | 'bulk';
  incident_id: string | null;
  status: AdjustmentStatus;
  created_at: string;
  /** この加入者に払う額。 */
  amount: number;
  /** 一括が差し引いた単発の額。 */
  netted: number;
  state: 'pending' | 'done' | 'failed' | 'held' | 'reversed';
  /** 単発で、インシデントの取りすぎとは別件だと明示した。 */
  separate: boolean;
  /** 払う(払った)もの。却下・取り消し・失敗でない。 */
  live: boolean;
}

/** 根拠の引用。サーバーの形は {id, type, label, source_ref?, doc_id?, ref_id?, …}。 */
export interface Citation {
  id: string;
  kind: string;
  label: string;
  /** 出典(文書名とページ・条項、苦情 ID など)。 */
  source_ref: string | null;
  ref_id: string | null;
  /** 文書の引用(例: tariff:T-014:v3:c3)。タリフの全文を開いて、その条項を示すのに使う。 */
  doc_id: string | null;
}

export interface ToolNote {
  name: string;
  status: string;
}

/** Copilot が作った是正の下書き(services の copilot.tools.propose_adjustment の draft と同じ形)。 */
export interface ProposalDraft {
  kind: AdjustmentKind;
  scope: 'single' | 'bulk';
  reason: string;
  rollback_plan: string;
  evidence: EvidenceIn[];
  sub_token: string | null;
  incident_id: string | null;
  amount: number | null;
  amount_mode: 'fixed' | 'overcharged';
  tariff_id: string | null;
  to_version: string | null;
  partner_id: string | null;
  usage_date: string | null;
}

/** GET /ops/traces/{trace_id} の区間。 */
export interface TraceSpan {
  span_id: string;
  parent: string | null;
  name: string;
  started_at: string;
  duration_ms: number | null;
  attrs: Record<string, unknown>;
}

export interface TraceView {
  trace_id: string;
  spans: TraceSpan[];
  llm_calls: { call_id: string; at: string; purpose: string; model: string; input_tokens: number; output_tokens: number; latency_ms: number | null; outcome: string }[];
}

/** 全件をたどる一覧の1ページ(GET /incidents/{id}/affected、GET /adjustments/{id}/items)。 */
export interface Page<T> {
  total: number;
  items: T[];
  next_after: string | null;
}

export interface AffectedSubscriber {
  sub_token: string;
  circle: string | null;
  amount_over: number;
  amount_under: number;
  findings: number;
}

export interface ProposalNote {
  adjustment_id: string | null;
  kind: string;
  scope: string;
  status: string | null;
  subscriber_count: number | null;
  total_amount: number | null;
}

/** copilot の1回の答え(POST …/messages と POST …/explain で同じ形)。 */
export interface CopilotReply {
  session_id: string | null;
  content: string;
  citations: Citation[];
  tool_calls: ToolNote[];
  degraded: boolean;
  degraded_reason: string | null;
  /** 根拠が足りず、答えを控えた。 */
  abstained: boolean;
  /** 出力の検査で止めた。 */
  blocked: boolean;
  /** copilot が出した是正の提案(承認待ちに入っている)。 */
  proposals: ProposalNote[];
  /** 提案にしなかった下書き(外から来た文を読んだ後など)。 */
  /** 外から来た文(苦情など)を読んだ後の提案は、ここに下書きとして返る。人が確かめて出す。 */
  proposal_drafts: ProposalDraft[];
  trace_id: string | null;
  /** 答えたエージェント(ADR 0013): 加入者は請求の問い合わせ、インシデントは収益保証。 */
  agent: CopilotAgent | null;
  /** 答えた LLM のモデル。呼ばなかったら null。 */
  model: string | null;
  /** 速いモデルが引用の確かめに落ちたので、強いモデルで答え直した。 */
  escalated: boolean;
}

export type CopilotAgent = 'billing_inquiry' | 'revenue_assurance';

export interface UnmaskResult {
  kind: string | null;
  clear: string;
}

export type AdjustmentKind = 'credit' | 'tariff_rollback' | 'settlement_hold';
export type AdjustmentStatus = 'proposed' | 'approved' | 'rejected' | 'executed' | 'reconciled' | 'reversed' | 'failed';

export interface Approval {
  approver: string;
  role: string;
  decision: 'approved' | 'rejected';
  comment: string;
  decided_at: string;
}

export interface Adjustment {
  adjustment_id: string;
  kind: AdjustmentKind;
  scope: 'single' | 'bulk';
  subscriber_count: number;
  total_amount: number;
  requested_by: string;
  approved_by: string[];
  status: AdjustmentStatus;
  incident_id: string | null;
  reason: string;
  params: Record<string, unknown>;
  evidence: Evidence[];
  rollback_plan: string;
  created_at: string;
  updated_at: string;
  executed_at: string | null;
  reconciliation: Record<string, unknown> | null;
  approvals: Approval[];
  /** そろえる承認。"a|b" は、どちらか1人でよいことを表す。 */
  required_approvals: string[];
  /** まだ出ていない承認。proposed のときだけ意味がある。 */
  missing_approvals: string[];
  item_states: { pending: number; done: number; failed: number; held: number; reversed: number };
  reversal_requested: boolean;
  /** 取り消しの依頼。依頼だけでは何も動かない。依頼者とは別の承認者の承認がそろうと executor が戻す。 */
  reversal: Reversal | null;
  /** 実行が止まり、人の確認(やり直しか取り消し)を待っている。 */
  needs_attention: boolean;
  /** 失敗と保留の対象の、理由ごとの件数。 */
  item_issues: { failed: Record<string, number>; held: Record<string, number> };
  /** status=failed のときの理由(操作と HTTP の状態だけ)。 */
  failure: Record<string, unknown> | null;
  /** GET /adjustments/{id}?items=N のときだけ。対象の加入者。 */
  items?: AdjustmentItem[];
}

export interface Reversal {
  state: 'requested' | 'approved';
  requested_by: string;
  reason: string;
  approvals: Approval[];
  required_approvals: string[];
  missing_approvals: string[];
}

export interface AdjustmentItem {
  sub_token: string;
  amount: number;
  batch_no: number;
  state: 'pending' | 'done' | 'failed' | 'held' | 'reversed';
  /** held のとき: deactivated(解約した番号)| holder_changed(持ち主が替わったかもしれない)| not_in_ledger */
  held_reason: string | null;
  /** failed のとき: なぜ失敗したか(not_in_vault / ocs_not_found / ocs_conflict / ocs_rejected / ocs_refused / no_credit_ref / unknown) */
  failure: { reason: string; http_status: number | null } | null;
}

/** 一覧の行の、その件の是正の要約(是正が無ければ null)。top はいちばん人の手のかかる状態。 */
export type RemediationState = 'needs_attention' | 'failed' | 'reversal_pending' | 'proposed' | 'running' | 'done';
export interface Remediation {
  counts: Partial<Record<RemediationState, number>>;
  top: RemediationState;
}

export interface EvidenceIn {
  type: string; // 小文字と _ だけ(incident, finding, tariff_clause, log …)
  ref: string;
  note?: string;
}

/** POST /adjustments の入力(services の AdjustmentIn と同じ。知らない項目は断られる)。 */
export interface AdjustmentProposal {
  kind: AdjustmentKind;
  scope: 'single' | 'bulk';
  reason: string;
  rollback_plan: string;
  evidence: EvidenceIn[];
  sub_token?: string;
  incident_id?: string;
  amount?: number;
  amount_mode?: 'fixed' | 'overcharged';
  tariff_id?: string;
  to_version?: string;
  partner_id?: string;
  usage_date?: string;
  /** 単発の補償: インシデントの取りすぎとは別件(一括の補償と重なっても出せる)。 */
  separate?: boolean;
}

export interface CopilotSession {
  session_id: string;
  scope_type: 'incident' | 'subscriber';
  scope_id: string;
  /** false のとき、言語モデルにつながっていない(縮退モード)。 */
  llm_available: boolean;
}

export interface AuditEvent {
  seq: number;
  at: string;
  actor: string;
  actor_roles: string[];
  event: string;
  outcome: 'allowed' | 'denied' | 'error';
  object_type: string | null;
  object_id: string | null;
  detail: Record<string, unknown>;
  trace_id: string | null;
}

export interface AuditVerify {
  ok: boolean;
  rows: number;
  broken_at_seq: number | null;
}

export interface LlmWindow {
  calls: number;
  errors: number;
  error_rate: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
}

/** GET /ops/metrics */
export interface OpsMetrics {
  generated_at: string | null;
  pipeline: {
    component: string;
    last_event_time: string | null;
    records: number;
    errors: number;
    lag_seconds: number | null;
    idle_seconds: number | null;
    error_rate: number;
    /** 最後にエラーを数えた時刻。 */
    last_error_at: string | null;
    /** いま落ちている(最後の更新でエラーを数えた)。累計の errors は直った後も残る。 */
    failing: boolean;
  }[];
  api: { window_minutes: number; requests: number; errors_5xx: number; denied: number; error_rate: number; p50_ms: number | null; p95_ms: number | null };
  /** 取り込んだ苦情の量(管理は既存の CRM。ここは増え方を見るだけ)。 */
  complaints: {
    days: number;
    total: number;
    previous_total: number;
    by_day: { day: string; count: number }[];
    by_circle: { circle: string | null; count: number; previous: number }[];
    by_plan: { plan: string | null; count: number; previous: number }[];
  } | null;
  llm: {
    last_24h: LlmWindow;
    all_time: LlmWindow;
    by_model: { model: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: number }[];
    copilot_turns_24h: number;
    degraded_turns_24h: number;
  };
  revenue: {
    /** overcharged は総額、overcharged_outstanding はそのうち補償でまだ返していない額。 */
    revenue_at_risk: { undercharged: number; overcharged: number; total: number; incidents: number; overcharged_outstanding: number };
    /** credits_refunded は突き合わせまで済んだ補償、credits_paid は実行の済んだ補償(突き合わせの前も)。 */
    leakage_recovered: { undercharge_stopped: number; incidents: number; credits_refunded: number; credited_subscribers: number; credits_paid: number; paid_items: number };
    incidents_open: number;
    incidents_by_status: Record<string, number>;
    time_to_detect_seconds: { incidents: number; median: number | null; p95: number | null };
  };
  adjustments_by_status: Record<string, number>;
  security_24h: Record<string, number>;
}

export interface SearchResult {
  doc_id: string;
  kind: string;
  title: string;
  snippet: string;
  plan: string | null;
  circle: string | null;
  doc_date: string | null;
  source_ref: string | null;
  score: number | null;
}

export interface SearchResponse {
  /** hybrid: キーワード+意味。keyword: 意味の検索が使えず、キーワードだけ。 */
  mode: string;
  results: SearchResult[];
}

export interface SearchQuery {
  q: string;
  kind?: string;
  plan?: string;
  circle?: string;
  date_from?: string;
  date_to?: string;
}

/** GET /incidents/{id}/credit-preview。提案の前に、実際に払う人数と合計(サーバーが提案と同じ計算で数える)。 */
export interface CreditPreview {
  overcharged_subscribers: number;
  /** 単発で払い済みの人を差し引いた、払う人の数。 */
  subscriber_count: number;
  total_amount: number;
  netted: { subscribers: number } | null;
  overlapping_adjustments: string[];
  within_my_limit: boolean;
  limit_reason: string | null;
}

/** GET /tariffs/{tariff_id}/document。文書の順(料金表、条項の番号順)。 */
export interface TariffDocument {
  tariff_id: string;
  version: string;
  name: string | null;
  effective_from: string | null;
  source_doc: string | null;
  circles: string[];
  pack_price: number | null;
  rates: { service: string; rating_group: string; unit: string; unit_size: number; price_per_unit: number }[];
  zero_rated_groups: string[];
  sections: { doc_id: string; title: string; body: string; source_ref: string | null }[];
  versions: { version: string; effective_from: string | null }[];
}

/** ライブの流れ(GET /live/stream)の段。 */
export type LiveStage = 'arrived' | 'masked' | 'stored' | 'detected' | 'alarm' | 'incident';

/** 流れの出来事1つ。t はそのことが起きた時刻。 */
export interface LiveEvent {
  type: 'event';
  seq: number;
  t: string;
  stage: LiveStage;
  file?: string | null;
  count?: number | null;
  rejected?: number;
  expected?: number;
  incomplete?: boolean;
  control?: string;
  alarm_id?: string;
  state?: 'opened' | 'cleared';
  incident_id?: string;
  title?: string;
}

/** 流れ図用の要約(2 秒ごと。つながりの生存確認も兼ねる)。 */
export interface LiveSummary {
  type: 'summary';
  t: string;
  stages: Record<LiveStage, { per_min: number; waiting: number; oldest_wait_s: number }>;
}
