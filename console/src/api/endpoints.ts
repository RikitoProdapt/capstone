// エンドポイントごとの関数。画面はここだけを呼ぶ。
// 経路・入力・応答の形は services/src/racopilot/api/routes.py に合わせてある。
// 応答は normalize* を通して、欠けた値を既定で埋める(画面側で undefined を踏まないため)。
import { ApiClient } from './client';
import type {
  ComplaintCounts,
  CreditPreview,
  RemediationState,
  TariffDocument,
  IncidentStatus,
  BillCredit,
  Adjustment,
  AdjustmentProposal,
  Alarm,
  AuditEvent,
  AuditVerify,
  Bill,
  Citation,
  CopilotReply,
  CopilotSession,
  Evidence,
  Impact,
  ImpactView,
  Incident,
  IncidentDetail,
  LlmWindow,
  LoginResponse,
  Me,
  OpsMetrics,
  ProposalNote,
  DegreeQuery,
  DegreeTables,
  DegreeYardstick,
  RechargeLine,
  FindingLine,
  SearchQuery,
  SearchResponse,
  TariffChange,
  UnmaskResult,
  Reversal,
  ProposalDraft,
  TraceView,
  Page,
  AffectedSubscriber,
  AdjustmentItem,
  Limit,
} from './types';
import { requiredApprovals } from '../lib/logic';

type Raw = Record<string, unknown>;

const obj = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown, d = ''): string => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : d);
const strOrNull = (v: unknown): string | null => (v === null || v === undefined ? null : str(v));
const num = (v: unknown, d = 0): number => {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v) : NaN;
  return Number.isFinite(n) ? n : d;
};
const numOrNull = (v: unknown): number | null => (v === null || v === undefined || v === '' ? null : num(v));
const counts = (v: unknown): Record<string, number> => Object.fromEntries(Object.entries(obj(v)).map(([k, n]) => [k, num(n)]));
const pairs = (v: unknown) => arr(v).map((p) => ({ column: str(obj(p).column), value: str(obj(p).value) }));
const enc = encodeURIComponent;

/** 原因の根拠は {kind, strength, text, alarm_ids}、是正の根拠は {type, ref, note}。どちらも同じ型にそろえる。 */
export function normalizeEvidence(v: unknown): Evidence {
  if (typeof v === 'string') return { text: v, ref_type: null, ref_id: null, strength: null, alarm_count: 0 };
  const o = obj(v);
  const ref = strOrNull(o.ref ?? o.ref_id);
  return {
    text: str(o.text ?? o.note) || ref || str(o.kind ?? o.type),
    ref_type: strOrNull(o.kind ?? o.type ?? o.ref_type),
    ref_id: ref,
    strength: numOrNull(o.strength),
    alarm_count: arr(o.alarm_ids).length,
  };
}

export function normalizeImpact(v: unknown): Impact {
  const o = obj(v);
  const m = o.measured ? obj(o.measured) : null;
  const e = o.estimate ? obj(o.estimate) : null;
  return {
    subscribers: num(o.subscribers),
    amount_over: num(o.amount_over),
    amount_under: num(o.amount_under),
    estimated: o.estimated === true,
    by_circle: arr(o.by_circle).map((r) => {
      const ro = obj(r);
      return { circle: str(ro.circle), subscribers: num(ro.subscribers), amount_over: num(ro.amount_over), amount_under: num(ro.amount_under) };
    }),
    measured: m && { subscribers: num(m.subscribers), amount_over: num(m.amount_over), amount_under: num(m.amount_under), findings: num(m.findings) },
    estimate: e && { amount_under: num(e.amount_under), amount_over: num(e.amount_over), missing_records: num(e.missing_records), basis: str(e.basis) },
  };
}

export function normalizeIncident(v: unknown): Incident {
  const o = obj(v);
  // 一覧は top_cause だけ、詳細は causes の全件。
  const top = o.top_cause ? obj(o.top_cause) : null;
  const causes = Array.isArray(o.causes) ? o.causes : top ? [top] : [];
  return {
    incident_id: str(o.incident_id),
    status: str(o.status, 'open') as Incident['status'],
    title: str(o.title),
    signature: pairs(o.signature),
    opened_at: str(o.opened_at),
    first_alarm_at: str(o.first_alarm_at ?? o.opened_at),
    updated_at: str(o.updated_at),
    alarm_count: num(o.alarm_count),
    causes: causes.map((c) => {
      const co = obj(c);
      return { cause: str(co.cause), score: num(co.score), evidence: arr(co.evidence).map(normalizeEvidence) };
    }),
    impact: normalizeImpact(o.impact),
    confirmed_cause: strOrNull(o.confirmed_cause),
    confirmed_by: strOrNull(o.confirmed_by),
    merged_into: strOrNull(o.merged_into),
    remediation: o.remediation
      ? (() => {
          const r = obj(o.remediation);
          return { counts: Object.fromEntries(Object.entries(obj(r.counts)).map(([k, v]) => [k, num(v)])), top: str(r.top) as RemediationState };
        })()
      : null,
    assigned_to: strOrNull(o.assigned_to),
    assigned_at: strOrNull(o.assigned_at),
    closure: o.closure
      ? (() => {
          const c = obj(o.closure);
          return { closed_at: str(c.closed_at), closed_by: str(c.closed_by), resolution: str(c.resolution), note: str(c.note) };
        })()
      : null,
  };
}

export function normalizeAlarm(v: unknown): Alarm {
  const o = obj(v);
  return {
    alarm_id: str(o.alarm_id),
    control: str(o.control),
    dims: obj(o.dims) as Alarm['dims'],
    bucket_start: str(o.bucket_start),
    count: num(o.count),
    amount_over: num(o.amount_over),
    amount_under: num(o.amount_under),
    subscribers: num(o.subscribers),
    first_event_time: strOrNull(o.first_event_time),
    last_event_time: strOrNull(o.last_event_time),
    first_detected_at: str(o.first_detected_at),
    updated_at: str(o.updated_at),
    status: o.status === 'cleared' ? 'cleared' : 'open',
    sample_refs: arr(o.sample_refs).map((r) => (typeof r === 'string' ? r : str(obj(r).ref_id ?? obj(r).id))),
  };
}

function normalizeIncidentDetail(v: unknown): IncidentDetail {
  const r = obj(v);
  const detail: IncidentDetail = {
    ...normalizeIncident(r),
    alarms: arr(r.alarms).map(normalizeAlarm),
    complaints: normalizeComplaintCounts(r.complaints),
    adjustments: arr(r.adjustments).map((a) => {
      const ao = obj(a);
      return {
        adjustment_id: str(ao.adjustment_id),
        kind: str(ao.kind, 'credit') as Adjustment['kind'],
        scope: ao.scope === 'bulk' ? 'bulk' : 'single',
        status: str(ao.status, 'proposed') as Adjustment['status'],
        subscriber_count: num(ao.subscriber_count),
        total_amount: num(ao.total_amount),
        requested_by: str(ao.requested_by),
        created_at: str(ao.created_at),
      };
    }),
  };
  if ('restricted_notes' in r) detail.restricted_notes = strOrNull(r.restricted_notes);
  return detail;
}

export function normalizeComplaintCounts(v: unknown): ComplaintCounts {
  const o = obj(v);
  const by = obj(o.by_status);
  return {
    related: num(o.related),
    by_status: { cause_confirmed: num(by.cause_confirmed), credited: num(by.credited), withdrawn: num(by.withdrawn) },
    pending: num(o.pending),
    unrelated: num(o.unrelated),
    needs_review: num(o.needs_review),
  };
}

/** {id, type, label, source_ref?, doc_id?, ref_id?}。id は "usage:REC…" のように種類が頭に付く。 */
export function normalizeCitation(v: unknown): Citation {
  const o = obj(v);
  const id = str(o.id);
  return {
    id,
    kind: str(o.type ?? o.kind, id.split(':')[0] || 'record'),
    label: str(o.label) || id,
    source_ref: strOrNull(o.source_ref),
    ref_id: strOrNull(o.ref_id ?? o.doc_id) ?? (id.includes(':') ? id.slice(id.indexOf(':') + 1) : id || null),
    doc_id: strOrNull(o.doc_id),
  };
}

function normalizeReversal(v: unknown): Reversal {
  const o = obj(v);
  return {
    state: o.state === 'approved' ? 'approved' : 'requested',
    requested_by: str(o.requested_by),
    reason: str(o.reason),
    approvals: arr(o.approvals).map((a) => {
      const ao = obj(a);
      return { approver: str(ao.approver), role: str(ao.role), decision: 'approved' as const, comment: str(ao.comment), decided_at: str(ao.decided_at) };
    }),
    required_approvals: arr(o.required_approvals).map((r) => str(r)),
    missing_approvals: arr(o.missing_approvals).map((r) => str(r)),
  };
}

function itemFailure(v: unknown): AdjustmentItem['failure'] {
  if (!v) return null;
  const f = obj(v);
  return { reason: str(f.reason, 'unknown'), http_status: f.http_status == null ? null : num(f.http_status) };
}

export function normalizeAdjustment(v: unknown): Adjustment {
  const o = obj(v);
  const kind = str(o.kind, 'credit') as Adjustment['kind'];
  const scope = o.scope === 'bulk' ? 'bulk' : 'single';
  const status = str(o.status, 'proposed') as Adjustment['status'];
  const approvals: Adjustment['approvals'] = arr(o.approvals).map((a) => {
    const ao = obj(a);
    return {
      approver: str(ao.approver),
      role: str(ao.role),
      decision: ao.decision === 'rejected' ? 'rejected' : 'approved',
      comment: str(ao.comment),
      decided_at: str(ao.decided_at),
    };
  });
  const required = arr(o.required_approvals).map((r) => str(r));
  const required_approvals = required.length ? required : requiredApprovals(kind, scope);
  const have = new Set(approvals.filter((a) => a.decision === 'approved').map((a) => a.role));
  const st = obj(o.item_states);
  return {
    adjustment_id: str(o.adjustment_id),
    kind,
    scope,
    subscriber_count: num(o.subscriber_count),
    total_amount: num(o.total_amount),
    requested_by: str(o.requested_by),
    approved_by: arr(o.approved_by).map((a) => str(a)),
    status,
    incident_id: strOrNull(o.incident_id),
    reason: str(o.reason),
    params: obj(o.params),
    evidence: arr(o.evidence).map(normalizeEvidence),
    rollback_plan: str(o.rollback_plan),
    created_at: str(o.created_at),
    updated_at: str(o.updated_at ?? o.created_at),
    executed_at: strOrNull(o.executed_at),
    reconciliation: o.reconciliation ? obj(o.reconciliation) : null,
    approvals,
    required_approvals,
    missing_approvals: Array.isArray(o.missing_approvals)
      ? o.missing_approvals.map((r) => str(r))
      : status === 'proposed'
        ? required_approvals.filter((r) => !r.split('|').some((x) => have.has(x)))
        : [],
    item_states: { pending: num(st.pending), done: num(st.done), failed: num(st.failed), held: num(st.held), reversed: num(st.reversed) },
    reversal_requested: o.reversal_requested === true,
    reversal: o.reversal ? normalizeReversal(o.reversal) : null,
    needs_attention: o.needs_attention === true,
    item_issues: (() => {
      const ii = obj(o.item_issues);
      const m = (x: unknown) => Object.fromEntries(Object.entries(obj(x)).map(([k, v]) => [k, num(v)]));
      return { failed: m(ii.failed), held: m(ii.held) };
    })(),
    failure: o.failure ? obj(o.failure) : null,
    ...(Array.isArray(o.items)
      ? {
          items: o.items.map((x) => {
            const io = obj(x);
            const state = str(io.state, 'pending');
            return {
              sub_token: str(io.sub_token),
              amount: num(io.amount),
              batch_no: num(io.batch_no),
              state: (['pending', 'done', 'failed', 'held', 'reversed'].includes(state) ? state : 'pending') as AdjustmentItem['state'],
              held_reason: io.held_reason == null ? null : str(io.held_reason),
              failure: itemFailure(io.failure),
            };
          }),
        }
      : {}),
  };
}

function normalizeMe(v: unknown): Me {
  const o = obj(v);
  return {
    user_id: str(o.user_id),
    display_name: str(o.display_name) || str(o.user_id),
    roles: arr(o.roles).map((r) => str(r)) as Me['roles'],
    entitlements: arr(o.entitlements).map((r) => str(r)),
    circle: strOrNull(o.circle),
    channel: strOrNull(o.channel),
    limits: arr(o.limits).map((x) => {
      const lo = obj(x);
      return {
        role: str(lo.role),
        action: lo.action === 'approve' ? 'approve' : 'propose',
        kind: str(lo.kind, 'credit') as Limit['kind'],
        scope: lo.scope === 'bulk' ? 'bulk' : 'single',
        max_per_subscriber: numOrNull(lo.max_per_subscriber),
        max_total: numOrNull(lo.max_total),
      };
    }),
  };
}

function normalizeDraft(v: unknown): ProposalDraft {
  const o = obj(v);
  const kind = str(o.kind, 'credit');
  return {
    kind: (['credit', 'tariff_rollback', 'settlement_hold'].includes(kind) ? kind : 'credit') as ProposalDraft['kind'],
    scope: o.scope === 'bulk' ? 'bulk' : 'single',
    reason: str(o.reason),
    rollback_plan: str(o.rollback_plan),
    evidence: arr(o.evidence).map((e) => {
      const eo = obj(e);
      return { type: str(eo.type, 'record'), ref: str(eo.ref), note: str(eo.note) || undefined };
    }),
    sub_token: strOrNull(o.sub_token),
    incident_id: strOrNull(o.incident_id),
    amount: numOrNull(o.amount),
    amount_mode: o.amount_mode === 'overcharged' ? 'overcharged' : 'fixed',
    tariff_id: strOrNull(o.tariff_id),
    to_version: strOrNull(o.to_version),
    partner_id: strOrNull(o.partner_id),
    usage_date: strOrNull(o.usage_date),
  };
}

function normalizeProposalNote(v: unknown): ProposalNote {
  const o = obj(v);
  return {
    adjustment_id: strOrNull(o.adjustment_id),
    kind: str(o.kind),
    scope: str(o.scope),
    status: strOrNull(o.status),
    subscriber_count: numOrNull(o.subscriber_count),
    total_amount: numOrNull(o.total_amount),
  };
}

/** TurnResult.as_dict()。trace id は応答のヘッダから取る。 */
export function normalizeReply(v: unknown, traceId: string | null = null): CopilotReply {
  const o = obj(v);
  return {
    session_id: strOrNull(o.session_id),
    content: str(o.answer),
    citations: arr(o.citations).map(normalizeCitation),
    tool_calls: arr(o.tool_calls).map((t) => ({ name: str(obj(t).name), status: str(obj(t).status, 'ok') })),
    degraded: o.degraded === true,
    degraded_reason: strOrNull(o.degraded_reason),
    abstained: o.abstained === true,
    blocked: o.blocked === true,
    proposals: arr(o.proposals).map(normalizeProposalNote),
    proposal_drafts: arr(o.proposal_drafts).map(normalizeDraft),
    trace_id: traceId,
    agent: o.agent === 'billing_inquiry' || o.agent === 'revenue_assurance' ? o.agent : null,
    model: strOrNull(o.model),
    escalated: o.escalated === true,
  };
}

const normalizeRecharge = (r: unknown): RechargeLine => {
  const ro = obj(r);
  return {
    recharge_id: str(ro.recharge_id),
    channel: str(ro.channel),
    amount: num(ro.amount),
    balance_before: num(ro.balance_before),
    balance_after: num(ro.balance_after),
    ts: str(ro.ts),
  };
};
const normalizeFinding = (f: unknown): FindingLine => {
  const fo = obj(f);
  return {
    finding_id: str(fo.finding_id),
    control: str(fo.control),
    ref_type: str(fo.ref_type),
    ref_id: str(fo.ref_id),
    event_time: str(fo.event_time),
    expected: numOrNull(fo.expected),
    actual: numOrNull(fo.actual),
    delta: numOrNull(fo.delta),
  };
};

export function normalizeBill(v: unknown, subToken: string, rechargesOnly = false): Bill {
  const o = obj(v);
  const p = o.period ? obj(o.period) : null;
  const t = o.totals ? obj(o.totals) : null;
  return {
    sub_token: str(o.sub_token, subToken),
    circle: strOrNull(o.circle),
    period: p && { from: str(p.from), to: str(p.to) },
    totals: t && {
      usage_records: num(t.usage_records),
      charged_amount: num(t.charged_amount),
      recharge_count: num(t.recharge_count),
      recharged_amount: num(t.recharged_amount),
      findings: num(t.findings),
      overcharged: num(t.overcharged),
      undercharged: num(t.undercharged),
    },
    usage_summary: arr(o.usage_summary).map((g) => {
      const go = obj(g);
      return {
        service: str(go.service),
        rating_group: str(go.rating_group),
        tariff_id: str(go.tariff_id),
        unit: str(go.unit),
        count: num(go.count),
        quantity: num(go.quantity),
        amount: num(go.amount),
        unrated: num(go.unrated),
      };
    }),
    usage: arr(o.usage).map((u) => {
      const uo = obj(u);
      return {
        record_id: str(uo.record_id),
        service: str(uo.service),
        rating_group: str(uo.rating_group),
        unit: str(uo.unit),
        start_time: str(uo.start_time),
        quantity: num(uo.quantity),
        tariff_id: str(uo.tariff_id),
        rated_amount: numOrNull(uo.rated_amount),
        cell_cluster: strOrNull(uo.cell_cluster),
      };
    }),
    usage_truncated: o.usage_truncated === true,
    recharges: arr(o.recharges).map(normalizeRecharge),
    findings: arr(o.findings).map(normalizeFinding),
    recharges_only: rechargesOnly,
    complaints: arr(o.complaints).map((c) => {
      const co = obj(c);
      const st = str(co.status);
      return {
        complaint_id: str(co.complaint_id),
        incident_id: str(co.incident_id),
        cause: str(co.cause),
        status: st === 'credited' || st === 'withdrawn' ? st : 'cause_confirmed',
        related: co.related === true ? true : null,
        related_reason: strOrNull(co.related_reason),
        updated_at: str(co.updated_at),
        received_on: strOrNull(co.received_on),
      };
    }),
    credits: arr(o.credits).map((c) => {
      const co = obj(c);
      return {
        adjustment_id: str(co.adjustment_id),
        scope: co.scope === 'bulk' ? 'bulk' : 'single',
        incident_id: strOrNull(co.incident_id),
        status: str(co.status) as BillCredit['status'],
        created_at: str(co.created_at),
        amount: num(co.amount),
        netted: num(co.netted),
        state: str(co.state) as BillCredit['state'],
        separate: co.separate === true,
        live: co.live === true,
      };
    }),
  };
}

function normalizeLlm(v: unknown): LlmWindow {
  const o = obj(v);
  return {
    calls: num(o.calls),
    errors: num(o.errors),
    error_rate: num(o.error_rate),
    input_tokens: num(o.input_tokens),
    output_tokens: num(o.output_tokens),
    cost_usd: num(o.cost_usd),
    p50_latency_ms: numOrNull(o.p50_latency_ms),
    p95_latency_ms: numOrNull(o.p95_latency_ms),
  };
}

export function normalizeMetrics(v: unknown): OpsMetrics {
  const o = obj(v);
  const api = obj(o.api);
  const llm = obj(o.llm);
  const rev = obj(o.revenue);
  const risk = obj(rev.revenue_at_risk);
  const rec = obj(rev.leakage_recovered);
  const ttd = obj(rev.time_to_detect_seconds);
  const cp = o.complaints ? obj(o.complaints) : null;
  const complaints = cp
    ? {
        days: num(cp.days),
        total: num(cp.total),
        previous_total: num(cp.previous_total),
        by_day: arr(cp.by_day).map((x) => ({ day: str(obj(x).day), count: num(obj(x).count) })),
        by_circle: arr(cp.by_circle).map((x) => ({ circle: strOrNull(obj(x).circle), count: num(obj(x).count), previous: num(obj(x).previous) })),
        by_plan: arr(cp.by_plan).map((x) => ({ plan: strOrNull(obj(x).plan), count: num(obj(x).count), previous: num(obj(x).previous) })),
      }
    : null;
  return {
    complaints,
    generated_at: strOrNull(o.generated_at),
    pipeline: arr(o.pipeline).map((c) => {
      const co = obj(c);
      return {
        component: str(co.component),
        last_error_at: strOrNull(co.last_error_at),
        failing: co.failing === true,
        last_event_time: strOrNull(co.last_event_time),
        records: num(co.records),
        errors: num(co.errors),
        lag_seconds: numOrNull(co.lag_seconds),
        idle_seconds: numOrNull(co.idle_seconds),
        error_rate: num(co.error_rate),
      };
    }),
    api: {
      window_minutes: num(api.window_minutes, 60),
      requests: num(api.requests),
      errors_5xx: num(api.errors_5xx),
      denied: num(api.denied),
      error_rate: num(api.error_rate),
      p50_ms: numOrNull(api.p50_ms),
      p95_ms: numOrNull(api.p95_ms),
    },
    llm: {
      last_24h: normalizeLlm(llm.last_24h),
      all_time: normalizeLlm(llm.all_time),
      by_model: arr(llm.by_model).map((m) => {
        const mo = obj(m);
        return { model: str(mo.model), calls: num(mo.calls), input_tokens: num(mo.input_tokens), output_tokens: num(mo.output_tokens), cost_usd: num(mo.cost_usd) };
      }),
      copilot_turns_24h: num(llm.copilot_turns_24h),
      degraded_turns_24h: num(llm.degraded_turns_24h),
    },
    revenue: {
      revenue_at_risk: {
        undercharged: num(risk.undercharged),
        overcharged: num(risk.overcharged),
        total: num(risk.total),
        incidents: num(risk.incidents),
        overcharged_outstanding: num(risk.overcharged_outstanding),
      },
      leakage_recovered: {
        undercharge_stopped: num(rec.undercharge_stopped),
        incidents: num(rec.incidents),
        credits_refunded: num(rec.credits_refunded),
        credited_subscribers: num(rec.credited_subscribers),
        credits_paid: num(rec.credits_paid),
        paid_items: num(rec.paid_items),
      },
      incidents_open: num(rev.incidents_open),
      incidents_by_status: counts(rev.incidents_by_status),
      time_to_detect_seconds: { incidents: num(ttd.incidents), median: numOrNull(ttd.median), p95: numOrNull(ttd.p95) },
    },
    adjustments_by_status: counts(obj(o.adjustments).by_status),
    security_24h: counts(o.security_24h),
  };
}

function normalizeAudit(a: unknown): AuditEvent {
  const o = obj(a);
  return {
    seq: num(o.seq),
    at: str(o.at),
    actor: str(o.actor),
    actor_roles: arr(o.actor_roles).map((r) => str(r)),
    event: str(o.event),
    outcome: str(o.outcome, 'allowed') as AuditEvent['outcome'],
    object_type: strOrNull(o.object_type),
    object_id: strOrNull(o.object_id),
    detail: obj(o.detail),
    trace_id: strOrNull(o.trace_id),
  };
}

export type AdjustmentAction = 'approve' | 'reject' | 'reverse' | 'reverse/approve' | 'reverse/reject' | 'retry';

export function makeApi(c: ApiClient) {
  return {
    /** POST /auth/login → {access_token, token_type, expires_at, user} */
    async login(user_id: string, password: string): Promise<LoginResponse> {
      const r = obj(await c.request('/auth/login', { method: 'POST', body: { user_id, password } }));
      const token = str(r.access_token);
      c.setToken(token);
      return { token, user: normalizeMe(r.user) };
    },
    /** GET /live/stream: 流れの出来事と要約を、1行ずつ受け取る。after は最後に受けた seq(つなぎ直したときに続きから)。 */
    liveStream(after: number | null, onLine: (line: unknown) => void, signal: AbortSignal): Promise<void> {
      return c.stream('/live/stream', { after: after ?? undefined }, onLine, signal);
    },
    /** GET /auth/demo-users。デモ用の環境だけ(ほかは 404 → null)。 */
    async demoUsers(): Promise<{ user_id: string; display_name: string; roles: string[] }[] | null> {
      try {
        const r = obj(await c.request('/auth/demo-users'));
        return arr(r.users).map((u) => {
          const o = obj(u);
          return { user_id: str(o.user_id), display_name: str(o.display_name), roles: arr(o.roles).map((x) => str(x)) };
        });
      } catch {
        return null;
      }
    },
    /** POST /auth/demo-login: パスワードなしで入る(デモ用の環境だけ)。 */
    async demoLogin(user_id: string): Promise<LoginResponse> {
      const r = obj(await c.request('/auth/demo-login', { method: 'POST', body: { user_id } }));
      const token = str(r.access_token);
      c.setToken(token);
      return { token, user: normalizeMe(r.user) };
    },
    async logout(): Promise<void> {
      try {
        await c.request('/auth/logout', { method: 'POST' });
      } finally {
        c.setToken(null);
      }
    },
    async me(): Promise<Me> {
      return normalizeMe(await c.request('/me'));
    },

    /** GET /incidents → {items, total, limit, offset}。merged は既定で入らない。 */
    async incidents(signal?: AbortSignal): Promise<Incident[]> {
      const r = obj(await c.request('/incidents', { query: { limit: 200 }, signal }));
      return arr(r.items).map(normalizeIncident);
    },
    /** 状態・担当で絞った一覧と、状態ごとの件数(タブの数)。counts は担当の絞り込みだけが効く。 */
    async incidentPage(
      f: { status: IncidentStatus[]; assignee?: string; unassigned?: boolean },
      signal?: AbortSignal,
    ): Promise<{ items: Incident[]; counts: Partial<Record<IncidentStatus, number>> }> {
      const r = obj(
        await c.request('/incidents', { query: { limit: 200, status: f.status, assignee: f.assignee, unassigned: f.unassigned || undefined }, signal }),
      );
      const counts = obj(r.counts);
      return { items: arr(r.items).map(normalizeIncident), counts: Object.fromEntries(Object.entries(counts).map(([k, v]) => [k, num(v)])) };
    },
    async creditPreview(id: string, mode: 'fixed' | 'overcharged', amount: number | null, signal?: AbortSignal): Promise<CreditPreview> {
      const o = obj(await c.request(`/incidents/${enc(id)}/credit-preview`, { query: { amount_mode: mode, amount: mode === 'fixed' ? amount : undefined }, signal }));
      const n = o.netted ? obj(o.netted) : null;
      return {
        overcharged_subscribers: num(o.overcharged_subscribers),
        subscriber_count: num(o.subscriber_count),
        total_amount: num(o.total_amount),
        netted: n && { subscribers: num(n.subscribers) },
        overlapping_adjustments: arr(o.overlapping_adjustments).map((x) => str(x)),
        within_my_limit: o.within_my_limit !== false,
        limit_reason: strOrNull(o.limit_reason),
      };
    },
    /** タリフ文書の全文。version か at(その日に効いていた版)。省けば最新の版。 */
    async tariffDocument(id: string, pick: { version?: string; at?: string }, signal?: AbortSignal): Promise<TariffDocument> {
      const o = obj(await c.request(`/tariffs/${enc(id)}/document`, { query: pick, signal }));
      return {
        tariff_id: str(o.tariff_id, id),
        version: str(o.version),
        name: strOrNull(o.name),
        effective_from: strOrNull(o.effective_from),
        source_doc: strOrNull(o.source_doc),
        circles: arr(o.circles).map((x) => str(x)),
        pack_price: o.pack_price === null || o.pack_price === undefined ? null : num(o.pack_price),
        rates: arr(o.rates).map((r) => {
          const ro = obj(r);
          return { service: str(ro.service), rating_group: str(ro.rating_group), unit: str(ro.unit), unit_size: num(ro.unit_size), price_per_unit: num(ro.price_per_unit) };
        }),
        zero_rated_groups: arr(o.zero_rated_groups).map((x) => str(x)),
        sections: arr(o.sections).map((x) => {
          const so = obj(x);
          return { doc_id: str(so.doc_id), title: str(so.title), body: str(so.body), source_ref: strOrNull(so.source_ref) };
        }),
        versions: arr(o.versions).map((x) => {
          const vo = obj(x);
          return { version: str(vo.version), effective_from: strOrNull(vo.effective_from) };
        }),
      };
    },
    async incident(id: string, signal?: AbortSignal): Promise<IncidentDetail> {
      return normalizeIncidentDetail(await c.request(`/incidents/${enc(id)}`, { signal }));
    },
    /** GET /incidents/{id}/impact → {stored, live, affected_total, top_subscribers, computed_at} */
    async impact(id: string, signal?: AbortSignal): Promise<ImpactView> {
      const r = obj(await c.request(`/incidents/${enc(id)}/impact`, { query: { top: 10 }, signal }));
      return {
        stored: normalizeImpact(r.stored),
        live: r.live ? normalizeImpact(r.live) : null,
        affected_total: num(r.affected_total),
        top_subscribers: arr(r.top_subscribers).map((s) => {
          const so = obj(s);
          return { sub_token: str(so.sub_token), circle: strOrNull(so.circle), amount_over: num(so.amount_over), amount_under: num(so.amount_under), findings: num(so.findings) };
        }),
        computed_at: strOrNull(r.computed_at),
      };
    },
    /** PUT /incidents/{id}/confirm {cause} */
    /** 確定。確定済みなら確定し直し(上書き)。 */
    async confirmCause(id: string, cause: string): Promise<void> {
      await c.request(`/incidents/${enc(id)}/confirm`, { method: 'PUT', body: { cause } });
    },
    /** 不正調査のメモに1件足す(不正調査だけ)。返るのはメモの全文。 */
    async addFraudNote(id: string, text: string): Promise<string> {
      const o = obj(await c.request(`/incidents/${enc(id)}/restricted-notes`, { method: 'POST', body: { text } }));
      return str(o.restricted_notes);
    },
    /** 確定の取り消し(別の原因がまだ決まらないとき)。reason は 10〜500 字。 */
    async withdrawCause(id: string, reason: string): Promise<void> {
      await c.request(`/incidents/${enc(id)}/confirm/withdraw`, { method: 'POST', body: { reason } });
    },

    /** GET /degree/tables → 見るもの × 軸 ごとに、過去と比べて並べた表 */
    async degreeTables(q: DegreeQuery, signal?: AbortSignal): Promise<DegreeTables> {
      const query: Record<string, string | number> = { width_minutes: q.width_minutes, limit: q.limit ?? 20 };
      if (q.end) query.end = q.end;
      if (q.as_of) query.as_of = q.as_of;
      if (q.watch) query.watch = q.watch;
      if (q.rank_by) query.rank_by = q.rank_by;
      const o = obj(await c.request('/degree/tables', { query, signal }));
      const bases = arr(o.bases).map((b) => str(b));
      const yard = (v: unknown): DegreeYardstick => {
        const y = obj(v);
        const opt = (x: unknown) => (typeof x === 'number' ? x : undefined);
        return {
          past: arr(y.past).map((x) => num(x)),
          median: opt(y.median),
          min: opt(y.min),
          max: opt(y.max),
          z: typeof y.z === 'number' ? y.z : y.z === null ? null : undefined,
          pct: opt(y.pct),
          ratio: typeof y.ratio === 'number' ? y.ratio : null,
          beyond: y.beyond === true,
        };
      };
      const periods: Record<string, Record<string, number>> = {};
      for (const [w, v] of Object.entries(obj(o.periods))) {
        periods[w] = Object.fromEntries(Object.entries(obj(v)).map(([b, n]) => [b, num(n)]));
      }
      return {
        end: str(o.end),
        as_of: str(o.as_of),
        width_seconds: num(o.width_seconds),
        bases,
        rank_by: str(o.rank_by),
        periods,
        tables: arr(o.tables).map((t) => {
          const to = obj(t);
          return {
            watch: str(to.watch),
            measure: str(to.measure),
            axis: str(to.axis),
            values: num(to.values),
            rows: arr(to.rows).map((r) => {
              const ro = obj(r);
              return {
                value: str(ro.value),
                now: typeof ro.now === 'number' ? ro.now : null,
                bases: Object.fromEntries(bases.map((b) => [b, yard(ro[b])])),
              };
            }),
          };
        }),
      };
    },

    /** GET /tariffs/changes?days=7 → {days, as_of, changes} */
    async tariffChanges(days = 7, signal?: AbortSignal): Promise<TariffChange[]> {
      const r = obj(await c.request('/tariffs/changes', { query: { days }, signal }));
      return arr(r.changes).map((t) => {
        const o = obj(t);
        return {
          change_id: str(o.change_id),
          tariff_id: str(o.tariff_id),
          tariff_name: strOrNull(o.tariff_name),
          kind: str(o.kind, 'document') as TariffChange['kind'],
          version: str(o.version),
          changed_at: str(o.changed_at),
          source: str(o.source),
          detail: obj(o.detail),
        };
      });
    },

    /** 期間を省くとサーバーの既定(直近 7 日)。 */
    async bill(subToken: string, signal?: AbortSignal, period?: { date_from?: string; date_to?: string }): Promise<Bill> {
      return normalizeBill(await c.request(`/subscribers/${enc(subToken)}/bill`, { query: period, signal }), subToken);
    },
    /** チャージの状況だけ(partner / retail は自分の経路の分だけが返る)。 */
    async recharges(subToken: string, signal?: AbortSignal): Promise<Bill> {
      return normalizeBill(await c.request(`/subscribers/${enc(subToken)}/recharges`, { signal }), subToken, true);
    },
    /** POST /subscribers/{sub_token}/explain {question?} → copilot の答えと同じ形 + bill */
    async explain(subToken: string, question: string): Promise<CopilotReply> {
      const r = await c.requestMeta(`/subscribers/${enc(subToken)}/explain`, { method: 'POST', body: question ? { question } : {} });
      return normalizeReply(r.data, r.traceId);
    },
    /** POST /unmask {token, reason} → {token, kind, value}。応答はサーバーにも残らない。 */
    async unmask(token: string, reason: string): Promise<UnmaskResult> {
      const o = obj(await c.request('/unmask', { method: 'POST', body: { token, reason } }));
      return { kind: strOrNull(o.kind), clear: str(o.value) };
    },

    async adjustments(signal?: AbortSignal, incidentId?: string): Promise<Adjustment[]> {
      const r = obj(await c.request('/adjustments', { query: { limit: 200, incident_id: incidentId }, signal }));
      return arr(r.items).map(normalizeAdjustment);
    },
    async propose(p: AdjustmentProposal): Promise<Adjustment> {
      return normalizeAdjustment(await c.request('/adjustments', { method: 'POST', body: p }));
    },
    /**
     * 影響を受けた加入者の全員を、ページ送りでたどる。order=amount は取りすぎの大きい順(画面で見る)、token はトークンの順(書き出し)。
     * 額の順の続きは(額, トークン)の組なので、1つの文字列(`額|トークン`)にして返し、受け取ったら分けて送る。
     */
    async incidentAffected(id: string, after: string | null, limit: number, signal?: AbortSignal, order: 'amount' | 'token' = 'token'): Promise<Page<AffectedSubscriber>> {
      const [afterAmount, afterToken] = order === 'amount' && after ? (after.split('|', 2) as [string, string]) : [undefined, after ?? undefined];
      const o = obj(await c.request(`/incidents/${enc(id)}/affected`, { query: { after: afterToken, after_amount: afterAmount, limit, order }, signal }));
      const next = strOrNull(o.next_after);
      return {
        total: num(o.total),
        next_after: next && order === 'amount' ? `${num(o.next_after_amount)}|${next}` : next,
        items: arr(o.items).map((x) => {
          const io = obj(x);
          return { sub_token: str(io.sub_token), circle: strOrNull(io.circle), amount_over: num(io.amount_over), amount_under: num(io.amount_under), findings: num(io.findings) };
        }),
      };
    },
    /** インシデントのアラームの全部を、アラーム ID の順にページ送りでたどる(詳細の alarms は 500 件まで)。 */
    async incidentAlarms(id: string, after: string | null, limit: number, signal?: AbortSignal): Promise<Page<Alarm>> {
      const o = obj(await c.request(`/incidents/${enc(id)}/alarms`, { query: { after: after ?? undefined, limit }, signal }));
      return { total: num(o.total), next_after: strOrNull(o.next_after), items: arr(o.items).map(normalizeAlarm) };
    },
    /** 是正の対象の全員を、ページ送りでたどる。 */
    /** state を渡すと、その状態の対象だけ(例: failed)。total もその件数。 */
    async adjustmentItems(id: string, after: string | null, limit: number, signal?: AbortSignal, state?: AdjustmentItem['state']): Promise<Page<AdjustmentItem>> {
      const o = obj(await c.request(`/adjustments/${enc(id)}/items`, { query: { after: after ?? undefined, limit, state }, signal }));
      const counts = obj(o.item_states);
      return {
        total: state ? num(counts[state]) : num(o.subscriber_count),
        next_after: strOrNull(o.next_after),
        items: arr(o.items).map((x) => {
          const io = obj(x);
          const state = str(io.state, 'pending');
          return {
            sub_token: str(io.sub_token),
            amount: num(io.amount),
            batch_no: num(io.batch_no),
            state: (['pending', 'done', 'failed', 'held', 'reversed'].includes(state) ? state : 'pending') as AdjustmentItem['state'],
            held_reason: io.held_reason == null ? null : str(io.held_reason),
            failure: itemFailure(io.failure),
          };
        }),
      };
    },
    /** 担当にできる人と、それぞれが担当している閉じていないインシデントの数。 */
    async assignees(signal?: AbortSignal): Promise<{ user_id: string; display_name: string; open_incidents: number }[]> {
      const o = obj(await c.request('/incidents/assignees', { signal }));
      return arr(o.items).map((x) => {
        const io = obj(x);
        return { user_id: str(io.user_id), display_name: str(io.display_name) || str(io.user_id), open_incidents: num(io.open_incidents) };
      });
    },
    /** 担当を決める。null で外す。 */
    async assign(id: string, userId: string | null): Promise<void> {
      await c.request(`/incidents/${enc(id)}/assignee`, { method: 'PUT', body: { user_id: userId } });
    },
    /** 人がインシデントを閉じる(incident.close)。note は 10〜1000 字。 */
    /** このインシデントを into にまとめる(人が同じ件と判断した)。 */
    async mergeIncident(id: string, into: string, reason: string): Promise<void> {
      await c.request(`/incidents/${enc(id)}/merge`, { method: 'POST', body: { into, reason } });
    },
    /** 条件(検査・場所の値)に合う開いたアラームを、別のインシデントに分ける。分けた先の ID を返す。 */
    async splitIncident(id: string, match: { control?: string; dims?: Record<string, string> }, reason: string): Promise<string> {
      const o = obj(await c.request(`/incidents/${enc(id)}/split`, { method: 'POST', body: { ...match, reason } }));
      return str(obj(o.into).incident_id);
    },
    async closeIncident(id: string, note: string): Promise<void> {
      await c.request(`/incidents/${enc(id)}/close`, { method: 'POST', body: { note } });
    },
    /** 1件と、対象の加入者(items 件まで)。 */
    async adjustment(id: string, items: number, signal?: AbortSignal): Promise<Adjustment> {
      return normalizeAdjustment(await c.request(`/adjustments/${enc(id)}`, { query: { items }, signal }));
    },
    /** reverse は {reason}(10 文字以上)、ほかは {comment}。 */
    async decide(id: string, action: AdjustmentAction, comment: string): Promise<void> {
      const body = action === 'reverse' ? { reason: comment } : { comment };
      await c.request(`/adjustments/${enc(id)}/${action}`, { method: 'POST', body });
    },

    async openCopilot(scope_type: 'incident' | 'subscriber', scope_id: string): Promise<CopilotSession> {
      const o = obj(await c.request('/copilot/sessions', { method: 'POST', body: { scope_type, scope_id } }));
      return { session_id: str(o.session_id), scope_type, scope_id, llm_available: o.llm_available !== false };
    },
    async sendCopilot(sessionId: string, message: string): Promise<CopilotReply> {
      const r = await c.requestMeta(`/copilot/sessions/${enc(sessionId)}/messages`, { method: 'POST', body: { message } });
      return normalizeReply(r.data, r.traceId);
    },

    /** GET /search?q=…&kind=&plan=&circle=&date_from=&date_to= */
    async search(q: SearchQuery, signal?: AbortSignal): Promise<SearchResponse> {
      const o = obj(await c.request('/search', { query: { ...q, limit: 20 }, signal }));
      return {
        mode: str(o.mode, 'keyword'),
        results: arr(o.results).map((r) => {
          const ro = obj(r);
          return {
            doc_id: str(ro.doc_id),
            kind: str(ro.kind),
            title: str(ro.title),
            snippet: str(ro.snippet),
            plan: strOrNull(ro.plan),
            circle: strOrNull(ro.circle),
            doc_date: strOrNull(ro.doc_date),
            source_ref: strOrNull(ro.source_ref),
            score: numOrNull(ro.score),
          };
        }),
      };
    },

    /** GET /audit → {items, next_before_seq}。trace_id で絞ると、その処理の監査記録だけになる。 */
    async audit(query: { event?: string; outcome?: string; trace_id?: string; limit?: number }, signal?: AbortSignal): Promise<AuditEvent[]> {
      const r = obj(await c.request('/audit', { query, signal }));
      return arr(r.items).map(normalizeAudit);
    },
    /** 1つの trace id の区間と、言語モデルの呼び出し(ops.traces: 分析担当とセキュリティ管理)。 */
    async trace(traceId: string, signal?: AbortSignal): Promise<TraceView> {
      const o = obj(await c.request(`/ops/traces/${enc(traceId)}`, { signal }));
      return {
        trace_id: str(o.trace_id),
        spans: arr(o.spans).map((x) => {
          const so = obj(x);
          return { span_id: str(so.span_id), parent: strOrNull(so.parent), name: str(so.name), started_at: str(so.started_at), duration_ms: numOrNull(so.duration_ms), attrs: obj(so.attrs) };
        }),
        llm_calls: arr(o.llm_calls).map((x) => {
          const lo = obj(x);
          return {
            call_id: str(lo.call_id), at: str(lo.at), purpose: str(lo.purpose), model: str(lo.model),
            input_tokens: num(lo.input_tokens), output_tokens: num(lo.output_tokens), latency_ms: numOrNull(lo.latency_ms), outcome: str(lo.outcome),
          };
        }),
      };
    },
    async auditVerify(signal?: AbortSignal): Promise<AuditVerify> {
      const o = obj(await c.request('/audit/verify', { signal }));
      return { ok: o.ok === true, rows: num(o.rows), broken_at_seq: numOrNull(o.broken_at_seq) };
    },
    async opsMetrics(signal?: AbortSignal): Promise<OpsMetrics> {
      return normalizeMetrics(await c.request('/ops/metrics', { signal }));
    },
  };
}

export type Api = ReturnType<typeof makeApi>;
