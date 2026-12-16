// 開発サーバー専用の合成データ(VITE_FIXTURES=1)。バックエンドなしで画面を見せるためのもの。
// 値はすべて作り物。トークンは一目で合成と分かる形(…SUB_FIXTURE00001)にしてある。
import type { Transport } from './client';

const now = Date.now();
const ago = (min: number) => new Date(now - min * 60_000).toISOString();
// トークンの形はサーバーと同じ(BASE32 の 12 文字)。中身は FIXTURE… で、合成と分かる。
const sub = (n: number, circle = '07') => `98XX-CIRCLE${circle}-SUB_FIXTUREAAAA${'BCDEFGHIJ'[n - 1] ?? 'Z'}`;
const trace = (n: number) => `f1c7${String(n).padStart(4, '0')}`.padEnd(32, '0');

interface FxUser {
  user_id: string;
  display_name: string;
  roles: string[];
  entitlements: string[];
  circle: string | null;
  channel: string | null;
}

export const FIXTURE_USERS: FxUser[] = [
  { user_id: 'analyst01', display_name: 'Priya Analyst (synthetic)', roles: ['ra_analyst'], entitlements: [], circle: null, channel: null },
  { user_id: 'care07', display_name: 'Rahul Care (synthetic)', roles: ['care_agent'], entitlements: ['unmask'], circle: 'CIRCLE07', channel: null },
  { user_id: 'ops01', display_name: 'Arjun Ops (synthetic)', roles: ['approver_ops'], entitlements: [], circle: null, channel: null },
  { user_id: 'fin01', display_name: 'Meera Finance (synthetic)', roles: ['approver_finance'], entitlements: [], circle: null, channel: null },
  { user_id: 'partner01', display_name: 'Vikram Partner (synthetic)', roles: ['partner_agent'], entitlements: [], circle: null, channel: 'partner' },
  { user_id: 'secadmin', display_name: 'Anita Security (synthetic)', roles: ['security_admin'], entitlements: [], circle: null, channel: null },
];

const incidents: Record<string, unknown>[] = [
  {
    incident_id: 'INC-FX-0001',
    status: 'open',
    title: 'T-014 data charged above tariff',
    signature: [
      { column: 'tariff_id', value: 'T-014' },
      { column: 'service', value: 'data' },
      { column: 'rating_group', value: 'default' },
    ],
    opened_at: ago(192),
    first_alarm_at: ago(194),
    updated_at: ago(2),
    alarm_count: 164,
    causes: [
      {
        cause: 'tariff',
        score: 0.86,
        evidence: [
          { kind: 'log', strength: 0.8, text: 'T-014 config v37 released 6 min before the first alarm (TARIFF_RELEASE T-014 v37)', alarm_ids: ['a', 'b'] },
          { kind: 'alarm', strength: 0.8, text: 'All 158 rating mismatches fall in T-014 · default (ALM-FX-A1)', alarm_ids: ['a', 'b'] },
          { kind: 'tariff_clause', strength: 0.8, text: 'Tariff T-014 v3 says ₹0.10/MB; charged ₹0.25/MB (T-014_v3.pdf p.2 §3.1)', alarm_ids: ['a', 'b'] },
        ],
      },
      {
        cause: 'mediation',
        score: 0.09,
        evidence: [{ kind: 'log', strength: 0.8, text: 'No mediation in/out gap in the same window (FILE_CLOSE)', alarm_ids: ['a', 'b'] }],
      },
      { cause: 'fraud', score: 0.03, evidence: [{ kind: 'alarm', strength: 0.2, text: 'Per-subscriber usage is normal', alarm_ids: [] }] },
    ],
    impact: {
      subscribers: 82140,
      amount_over: 4107000.0,
      amount_under: 0,
      estimated: false,
      by_circle: [
        { circle: 'CIRCLE07', subscribers: 31200, amount_over: 1560000, amount_under: 0 },
        { circle: 'CIRCLE03', subscribers: 24810, amount_over: 1240500, amount_under: 0 },
        { circle: 'CIRCLE11', subscribers: 16930, amount_over: 846500, amount_under: 0 },
        { circle: 'CIRCLE02', subscribers: 9200, amount_over: 460000, amount_under: 0 },
      ],
    },
    confirmed_cause: null,
    confirmed_by: null,
  },
  {
    incident_id: 'INC-FX-0002',
    status: 'open',
    title: 'Usage records missing from NE_FIXTUREMEDA',
    signature: [
      { column: 'ne_token', value: 'NE_FIXTUREMEDA' },
      { column: 'format', value: 'fw' },
    ],
    opened_at: ago(75),
    first_alarm_at: ago(77),
    updated_at: ago(4),
    alarm_count: 121,
    causes: [
      {
        cause: 'mediation',
        score: 0.78,
        evidence: [
          { kind: 'file', strength: 0.8, text: 'File sequence 000412–000419 missing (USG_med-fx_20261214_000420.dat)', alarm_ids: ['a', 'b'] },
          { kind: 'log', strength: 0.8, text: 'FILE_CLOSE records_in 5,210 vs records_out 3,980 (FILE_CLOSE seq=000411)', alarm_ids: ['a', 'b'] },
        ],
      },
      { cause: 'partner', score: 0.12, evidence: [{ kind: 'alarm', strength: 0.2, text: 'Roaming settlement matches', alarm_ids: [] }] },
    ],
    impact: {
      subscribers: 3120,
      amount_over: 0,
      amount_under: 96600.5,
      estimated: false,
      by_circle: [
        { circle: 'CIRCLE04', subscribers: 2030, amount_over: 0, amount_under: 62800.5 },
        { circle: 'CIRCLE09', subscribers: 1090, amount_over: 0, amount_under: 33800 },
      ],
    },
    confirmed_cause: null,
    confirmed_by: null,
  },
  {
    incident_id: 'INC-FX-0003',
    status: 'confirmed',
    title: '₹199 pack charged twice',
    signature: [
      { column: 'service', value: 'data' },
      { column: 'circle', value: 'CIRCLE07' },
    ],
    opened_at: ago(1480),
    first_alarm_at: ago(1483),
    updated_at: ago(300),
    alarm_count: 108,
    causes: [
      {
        cause: 'mediation',
        score: 0.64,
        evidence: [
          { kind: 'alarm', strength: 0.8, text: '2,310 record pairs identical except record_id (ALM-FX-C1)', alarm_ids: ['a', 'b'] },
          { kind: 'file', strength: 0.8, text: 'Not a resend (different record_id); the same file arrived from two elements (USG_med-fx2_20261213_000088.csv)', alarm_ids: ['a', 'b'] },
        ],
      },
      { cause: 'tariff', score: 0.21, evidence: [{ kind: 'alarm', strength: 0.2, text: 'No T-007 change in this period', alarm_ids: [] }] },
    ],
    impact: {
      subscribers: 2310,
      amount_over: 459690.0,
      amount_under: 0,
      estimated: false,
      by_circle: [{ circle: 'CIRCLE07', subscribers: 2310, amount_over: 459690, amount_under: 0 }],
    },
    confirmed_cause: 'mediation',
    confirmed_by: 'analyst01',
  },
  {
    incident_id: 'INC-FX-0004',
    status: 'open',
    title: 'Partner P-031 roaming settlement mismatch',
    signature: [
      { column: 'partner_id', value: 'P-031' },
      { column: 'service', value: 'roaming' },
    ],
    opened_at: ago(410),
    first_alarm_at: ago(412),
    updated_at: ago(31),
    alarm_count: 102,
    causes: [
      {
        cause: 'partner',
        score: 0.71,
        evidence: [
          { kind: 'settlement', strength: 0.8, text: 'Partner counts 18,420; we have 17,105 (STL_P-031_20261213.csv)', alarm_ids: ['a', 'b'] },
          { kind: 'log', strength: 0.8, text: 'PARTNER_SYNC failed 3 times in a row (PARTNER_SYNC status=timeout)', alarm_ids: ['a', 'b'] },
        ],
      },
      { cause: 'tariff', score: 0.18, evidence: [{ kind: 'tariff_clause', strength: 0.8, text: 'roam-data rate changed 2 days earlier (T-022 v5) (T-022_v5.pdf p.4 §5.2)', alarm_ids: ['a', 'b'] }] },
    ],
    impact: {
      subscribers: 1315,
      amount_over: 0,
      amount_under: 139825.0,
      estimated: true,
      measured: { subscribers: 1315, amount_over: 0, amount_under: 98625, findings: 1315 },
      estimate: { amount_over: 0, amount_under: 41200, missing_records: 530, basis: 'line_delta - record_findings' },
      by_circle: [
        { circle: 'CIRCLE01', subscribers: 870, amount_over: 0, amount_under: 65250 },
        { circle: 'CIRCLE07', subscribers: 445, amount_over: 0, amount_under: 33375 },
      ],
    },
    confirmed_cause: null,
    confirmed_by: null,
  },
  {
    // 装置ごとに別々に検知された重複課金を、人が INC-FX-0003 にまとめたもの
    incident_id: 'INC-FX-0006',
    status: 'merged',
    merged_into: 'INC-FX-0003',
    title: '₹199 pack charged twice · NE_FIXTUREMEDB',
    signature: [{ column: 'service', value: 'data' }, { column: 'circle', value: 'CIRCLE07' }],
    opened_at: ago(1460),
    first_alarm_at: ago(1462),
    updated_at: ago(600),
    alarm_count: 0,
    causes: [{ cause: 'mediation', score: 0.66, evidence: [] }],
    impact: { subscribers: 0, amount_over: 0, amount_under: 0, estimated: false, by_circle: [] },
    confirmed_cause: null,
    confirmed_by: null,
  },
];

const lateIncident = {
  incident_id: 'INC-FX-0005',
  status: 'open',
  title: 'Zero-rated data rising in cell cluster C-118',
  signature: [
    { column: 'cell_cluster', value: 'C-118' },
    { column: 'rating_group', value: 'zr-social' },
  ],
  opened_at: new Date().toISOString(),
  first_alarm_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  alarm_count: 14,
  causes: [
    {
      cause: 'fraud',
      score: 0.58,
      evidence: [
        { kind: 'alarm', strength: 0.8, text: 'zr-social volume 6.2× the usual maximum, concentrated in 38 subscribers (ALM-FX-E1)', alarm_ids: ['a', 'b'] },
        { kind: 'usage', strength: 0.8, text: 'Several subscribers on one device token (IMEI_FIXTUREAAAE)', alarm_ids: ['a', 'b'] },
      ],
    },
    { cause: 'tariff', score: 0.27, evidence: [{ kind: 'tariff_clause', strength: 0.8, text: 'T-019 zero-rates zr-social — may be legitimate (T-019_v2.pdf p.3 §4.1)', alarm_ids: ['a', 'b'] }] },
  ],
  impact: {
    subscribers: 38,
    amount_over: 0,
    amount_under: 21460.0,
    estimated: false,
    by_circle: [{ circle: 'CIRCLE07', subscribers: 38, amount_over: 0, amount_under: 21460 }],
  },
  confirmed_cause: null,
  confirmed_by: null,
};

function alarmsFor(id: string): unknown[] {
  const inc = incidents.find((i) => i.incident_id === id);
  if (!inc) return [];
  const sig = Object.fromEntries((inc.signature as { column: string; value: string }[]).map((p) => [p.column, p.value]));
  const impact = inc.impact as { amount_over: number; amount_under: number; subscribers: number };
  const base = {
    dims: sig,
    amount_over: 0,
    amount_under: 0,
    status: 'open',
    first_detected_at: inc.first_alarm_at,
    updated_at: inc.updated_at,
  };
  const over = impact.amount_over > 0;
  // 本物の詳細と同じく、件数(alarm_count)の分だけアラームを返す。大きい2件が半分、残りが残りの半分を分ける
  const n = Math.max(2, Number(inc.alarm_count) || 0);
  const rest = n - 2;
  const extra = Array.from({ length: rest }, (_, k) => ({
    ...base,
    alarm_id: `${id}-A${String(k + 3).padStart(3, '0')}`,
    control: id.endsWith('2') ? 'FILE_SEQUENCE_GAP' : id.endsWith('3') ? 'DUPLICATE_CHARGE' : id.endsWith('4') ? 'SETTLEMENT_MISMATCH' : id.endsWith('5') ? 'INVALID_ZERO_RATING' : 'RATING_MISMATCH',
    bucket_start: ago(180 - (k % 60) * 2),
    count: 40 + ((k * 37) % 90),
    amount_over: over ? Math.round((impact.amount_over * 0.5 * 100) / rest) / 100 : 0,
    amount_under: over ? 0 : Math.round((impact.amount_under * 0.5 * 100) / rest) / 100,
    subscribers: Math.max(1, Math.round((impact.subscribers * 0.5) / rest)),
    first_event_time: ago(180 - (k % 60) * 2),
    last_event_time: ago(178 - (k % 60) * 2),
    status: k % 11 === 10 ? 'cleared' : 'open',
    sample_refs: [`FXREC-${String(300 + k).padStart(6, '0')}`],
  }));
  return [
    {
      ...base,
      alarm_id: `${id}-A1`,
      control: id.endsWith('2') ? 'FILE_SEQUENCE_GAP' : id.endsWith('3') ? 'DUPLICATE_CHARGE' : id.endsWith('4') ? 'SETTLEMENT_MISMATCH' : id.endsWith('5') ? 'INVALID_ZERO_RATING' : 'RATING_MISMATCH',
      bucket_start: ago(180),
      count: 4210,
      amount_over: over ? impact.amount_over * (rest ? 0.21 : 0.42) : 0,
      amount_under: over ? 0 : impact.amount_under * (rest ? 0.21 : 0.42),
      subscribers: Math.round(impact.subscribers * 0.4),
      first_event_time: ago(196),
      last_event_time: ago(121),
      sample_refs: ['FXREC-000184', 'FXREC-000185', 'FXREC-000201'],
    },
    {
      ...base,
      alarm_id: `${id}-A2`,
      control: id.endsWith('2') ? 'MEDIATION_IN_OUT_DIFF' : 'RATING_MISMATCH',
      bucket_start: ago(120),
      count: 5630,
      amount_over: over ? impact.amount_over * (rest ? 0.29 : 0.58) : 0,
      amount_under: over ? 0 : impact.amount_under * (rest ? 0.29 : 0.58),
      subscribers: Math.round(impact.subscribers * 0.6),
      first_event_time: ago(120),
      last_event_time: ago(61),
      sample_refs: ['FXREC-000412', 'FXREC-000413'],
    },
    ...extra,
  ];
}

// 原因の確定で結び付けた苦情の数(ADR 0012)。確定した件だけにある
function complaintsFor(id: string): unknown {
  if (id === 'INC-FX-0003') return { related: 37, by_status: { cause_confirmed: 37 }, pending: 0, unrelated: 21, needs_review: 2 };
  return { related: 0, by_status: {}, pending: 0, unrelated: 0, needs_review: 0 };
}

const yard = (past: number[], now: number) => {
  const sorted = [...past].sort((x, y) => x - y);
  const median = sorted[Math.floor(sorted.length / 2)]!;
  const mad = [...past.map((x) => Math.abs(x - median))].sort((x, y) => x - y)[Math.floor(past.length / 2)]! || 1;
  return { past, median, min: sorted[0], max: sorted[sorted.length - 1], z: (now - median) / (1.4826 * mad), pct: past.filter((x) => x < now).length / past.length, ratio: median ? now / median : null, beyond: false };
};
const degreeRow = (value: string, now: number, day: number[], week: number[]) => ({ value, now, day: yard(day, now), week: yard(week, now) });
const degree = {
  end: ago(0),
  as_of: ago(0),
  width_seconds: 3600,
  bases: ['day', 'week'],
  rank_by: 'week',
  periods: { usage: { day: 13, week: 1 }, files: { day: 13, week: 1 }, recharge: { day: 13, week: 1 } },
  tables: [
    { watch: 'usage', measure: 'records', axis: 'ne_token', values: 3, rows: [
      degreeRow('NE_FIXTUREMEDA', 1120, [5210, 5100, 4980, 5320, 5600, 4800, 5050], [5210, 5180]),
      degreeRow('NE_FIXTUREBBBB', 4010, [3900, 4100, 4050, 3950, 4000, 4120, 3980], [3990, 4060]),
      degreeRow('NE_FIXTURECCCC', 2990, [3000, 2950, 3050, 3020, 2980, 3010, 2970], [3000, 2990]),
    ] },
    { watch: 'usage', measure: 'quantity', axis: 'cell_cluster', values: 2, rows: [
      degreeRow('C-118', 9120000, [1310000, 1250000, 1400000, 1470000, 990000, 1320000, 1290000], [1300000, 1350000]),
      degreeRow('C-204', 2210000, [2100000, 2300000, 2250000, 2180000, 2200000, 2260000, 2240000], [2220000, 2190000]),
    ] },
    { watch: 'files', measure: 'files', axis: 'ne_token', values: 2, rows: [
      degreeRow('NE_FIXTUREMEDA', 1, [12, 12, 12, 11, 12, 12, 12], [12, 12]),
      degreeRow('NE_FIXTUREBBBB', 12, [12, 12, 12, 12, 12, 12, 12], [12, 12]),
    ] },
    { watch: 'recharge', measure: 'recharges', axis: 'channel', values: 3, rows: [
      degreeRow('wallet', 820, [790, 810, 805, 830, 795, 800, 815], [800, 812]),
      degreeRow('retail', 410, [400, 420, 405, 415, 398, 402, 411], [405, 409]),
      degreeRow('partner', 120, [118, 125, 121, 119, 122, 117, 124], [120, 121]),
    ] },
  ],
};

const tariffChanges = [
  { change_id: '41', tariff_id: 'T-014', tariff_name: 'Data Saver 2GB', kind: 'config_release', version: 'v37', changed_at: ago(200), source: 'NE_FIXTUREACHGB', detail: { released_by: 'USR_FIXTURE0REL' } },
  { change_id: '40', tariff_id: 'T-022', kind: 'document', version: '5', changed_at: ago(2890), source: 'T-022_v5.pdf', detail: {} },
  { change_id: '39', tariff_id: 'T-014', kind: 'document', version: '3', changed_at: ago(7200), source: 'T-014_v3.pdf', detail: {} },
  { change_id: '38', tariff_id: 'T-007', kind: 'rollback', version: 'v11', changed_at: ago(9100), source: 'NE_FIXTUREACHGB', detail: {} },
];

const usage = [
  { record_id: 'FXREC-000260', service: 'data', rating_group: 'zr-social', unit: 'KB', start_time: ago(640), quantity: 51200, tariff_id: 'T-007', rated_amount: 0.0, cell_cluster: 'C-118', partner_id: null },
  { record_id: 'FXREC-000233', service: 'sms', rating_group: 'sms', unit: 'count', start_time: ago(1120), quantity: 1, tariff_id: 'T-007', rated_amount: 0.5, cell_cluster: 'C-118', partner_id: null },
  { record_id: 'FXREC-000201', service: 'voice', rating_group: 'local', unit: 'sec', start_time: ago(1310), quantity: 184, tariff_id: 'T-007', rated_amount: 2.0, cell_cluster: 'C-204', partner_id: null },
  { record_id: 'FXREC-000184', service: 'data', rating_group: 'default', unit: 'KB', start_time: ago(1500), quantity: 2048000, tariff_id: 'T-007', rated_amount: 199.0, cell_cluster: 'C-204', partner_id: null },
  { record_id: 'FXREC-000185', service: 'data', rating_group: 'default', unit: 'KB', start_time: ago(1500), quantity: 2048000, tariff_id: 'T-007', rated_amount: 199.0, cell_cluster: 'C-204', partner_id: null },
];
const rechargeRows = [
  { recharge_id: 'FXRCG-00093', ts: ago(900), channel: 'partner', amount: 100.0, balance_before: 112.0, balance_after: 212.0 },
  { recharge_id: 'FXRCG-00071', ts: ago(1560), channel: 'wallet', amount: 500.0, balance_before: 12.5, balance_after: 512.5 },
];
const period = () => ({ from: ago(7 * 1440), to: ago(0) });

function billFor(token: string) {
  return {
    sub_token: token,
    circle: /CIRCLE\d+/.exec(token)?.[0] ?? null,
    period: period(),
    usage_summary: [
      { service: 'data', rating_group: 'default', tariff_id: 'T-007', unit: 'KB', count: 2, quantity: 4096000, amount: 398.0, unrated: 0 },
      { service: 'voice', rating_group: 'local', tariff_id: 'T-007', unit: 'sec', count: 1, quantity: 184, amount: 2.0, unrated: 0 },
      { service: 'sms', rating_group: 'sms', tariff_id: 'T-007', unit: 'count', count: 1, quantity: 1, amount: 0.5, unrated: 0 },
      { service: 'data', rating_group: 'zr-social', tariff_id: 'T-007', unit: 'KB', count: 1, quantity: 51200, amount: 0, unrated: 0 },
    ],
    totals: { usage_records: 5, charged_amount: 400.5, recharge_count: 2, recharged_amount: 600.0, findings: 1, overcharged: 199.0, undercharged: 0 },
    recharges: rechargeRows,
    findings: [
      { finding_id: 'FXFND-0031', control: 'DUPLICATE_CHARGE', ref_type: 'usage', ref_id: 'FXREC-000185', event_time: ago(1500), expected: 0, actual: 199.0, delta: 199.0, tariff_id: 'T-007' },
    ],
    cell_clusters: [
      { cell_cluster: 'C-204', count: 3 },
      { cell_cluster: 'C-118', count: 2 },
    ],
    usage,
    usage_truncated: false,
    // この加入者の ₹199 の二重課金の苦情は、INC-FX-0003 の原因の確定で結び付き、dispute-triage-agentが合うと判定した
    complaints: token === sub(1)
      ? [{ complaint_id: 'FXCMP-0398', incident_id: 'INC-FX-0003', cause: 'mediation', status: 'cause_confirmed', related: true, related_reason: 'Says the ₹199 pack was taken twice on 13 Dec; matches the duplicate charge.', updated_at: ago(380), received_on: ago(60 * 26).slice(0, 10) }]
      : token === sub(2)
        ? [{ complaint_id: 'FXCMP-0421', incident_id: 'INC-FX-0003', cause: 'mediation', status: 'cause_confirmed', related: null, related_reason: null, updated_at: ago(1), received_on: ago(30).slice(0, 10) }]
        : [],
    // この加入者の ₹199 の二重課金は、INC-FX-0003 の一括の補償で返し終えている
    credits: token === sub(1)
      ? [{ adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f005', scope: 'bulk', incident_id: 'INC-FX-0003', status: 'executed', created_at: ago(400), amount: 199.0, netted: 0, state: 'done', separate: false, live: true }]
      : [],
  };
}

const adjustments: Record<string, unknown>[] = [
  {
    adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f001',
    kind: 'credit',
    scope: 'bulk',
    subscriber_count: 82140,
    total_amount: 4107000.0,
    requested_by: 'analyst01',
    approved_by: ['ops01'],
    status: 'proposed',
    incident_id: 'INC-FX-0001',
    reason: 'Overcharge from T-014 config v37. Refund ₹50 per subscriber.',
    params: { amount_mode: 'fixed', amount: 50 },
    evidence: [
      { type: 'incident', ref: 'INC-FX-0001', note: '158 rating mismatches, 82,140 subscribers' },
      { type: 'tariff_clause', ref: 'T-014_v3.pdf p.2 §3.1', note: 'Tariff rate ₹0.10/MB' },
    ],
    rollback_plan: 'Reverse each credit in the OCS. Reconcile per batch and stop on any mismatch.',
    created_at: ago(95),
    updated_at: ago(40),
    executed_at: null,
    reconciliation: null,
    approvals: [{ approver: 'ops01', role: 'approver_ops', decision: 'approved', comment: 'Evidence checked', decided_at: ago(40) }],
    required_approvals: ['approver_ops', 'approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, held: 0, reversed: 0 },
    reversal_requested: false,
  },
  {
    adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f002',
    kind: 'tariff_rollback',
    scope: 'bulk',
    subscriber_count: 0,
    total_amount: 0,
    requested_by: 'analyst01',
    approved_by: [],
    status: 'proposed',
    incident_id: 'INC-FX-0001',
    reason: 'Roll T-014 back to v36.',
    params: { tariff_id: 'T-014', to_version: 'v36' },
    evidence: [{ type: 'log', ref: 'TARIFF_RELEASE T-014 v37', note: 'Mismatches started 6 min after v37 release' }],
    rollback_plan: 'Re-release v37 if anything goes wrong.',
    created_at: ago(120),
    updated_at: ago(120),
    executed_at: null,
    reconciliation: null,
    approvals: [],
    required_approvals: ['approver_ops', 'approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, held: 0, reversed: 0 },
    reversal_requested: false,
  },
  {
    adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f003',
    kind: 'credit',
    scope: 'single',
    subscriber_count: 1,
    total_amount: 199.0,
    requested_by: 'care07',
    approved_by: ['ops01'],
    status: 'reconciled',
    incident_id: 'INC-FX-0003',
    reason: 'Refund the duplicate ₹199 charge.',
    params: { sub_token: sub(5) },
    evidence: [{ type: 'finding', ref: 'FXFND-0042', note: 'Duplicate charge finding' }],
    rollback_plan: 'Reverse in the OCS.',
    created_at: ago(520),
    updated_at: ago(470),
    executed_at: ago(480),
    reconciliation: { clean: true, items_done: 1, items_failed: 0, amount_credited: 199.0, mismatched: 0 },
    _items: { pending: 0, done: 1, failed: 0, reversed: 0 },
    approvals: [{ approver: 'ops01', role: 'approver_ops', decision: 'approved', comment: '', decided_at: ago(490) }],
    required_approvals: ['approver_ops|approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, held: 0, reversed: 0 },
    reversal_requested: false,
  },
  {
    adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f004',
    kind: 'settlement_hold',
    scope: 'single',
    subscriber_count: 0,
    total_amount: 98625.0,
    requested_by: 'ops01',
    approved_by: [],
    status: 'proposed',
    incident_id: 'INC-FX-0004',
    reason: 'Hold P-031 settlement for 12-13.',
    params: { partner_id: 'P-031', usage_date: '2026-12-13' },
    evidence: [{ type: 'settlement', ref: 'STL_P-031_20261213.csv', note: 'Count gap 1,315' }],
    rollback_plan: 'Release the hold.',
    created_at: ago(300),
    updated_at: ago(300),
    executed_at: null,
    reconciliation: null,
    approvals: [],
    required_approvals: ['approver_ops|approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, held: 0, reversed: 0 },
    reversal_requested: false,
  },
  {
    adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f005',
    kind: 'credit',
    scope: 'bulk',
    subscriber_count: 2310,
    total_amount: 459690.0,
    requested_by: 'analyst01',
    approved_by: ['ops01', 'fin01'],
    status: 'executed',
    incident_id: 'INC-FX-0003',
    reason: 'Refund the duplicate ₹199 pack charges.',
    params: { amount_mode: 'overcharged' },
    evidence: [{ type: 'incident', ref: 'INC-FX-0003', note: '2,310 duplicate charges' }],
    rollback_plan: 'Reverse each credit in the OCS.',
    created_at: ago(400),
    updated_at: ago(30),
    executed_at: ago(60),
    reconciliation: null,
    _items: { pending: 0, done: 2296, failed: 14, reversed: 0 },
    _attention: true,
    approvals: [
      { approver: 'ops01', role: 'approver_ops', decision: 'approved', comment: '', decided_at: ago(380) },
      { approver: 'fin01', role: 'approver_finance', decision: 'approved', comment: '', decided_at: ago(370) },
    ],
    required_approvals: ['approver_ops', 'approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, held: 0, reversed: 0 },
    reversal_requested: false,
  },
  {
    adjustment_id: 'a1f1c0de-0000-4000-8000-00000000f006',
    kind: 'credit',
    scope: 'single',
    subscriber_count: 1,
    total_amount: 79.0,
    requested_by: 'care07',
    approved_by: ['ops01'],
    status: 'reconciled',
    incident_id: null,
    reason: 'Goodwill credit for a dropped data session.',
    params: { sub_token: sub(2), amount_mode: 'fixed', amount: 79 },
    evidence: [{ type: 'subscriber_bill', ref: sub(2) }],
    rollback_plan: 'Reverse in the OCS.',
    created_at: ago(900),
    updated_at: ago(20),
    executed_at: ago(860),
    reconciliation: { clean: true, items_done: 1, items_failed: 0, amount_credited: 79.0, mismatched: 0 },
    _items: { pending: 0, done: 1, failed: 0, reversed: 0 },
    _reversal: { state: 'requested', requested_by: 'analyst01', reason: 'The session was not dropped; usage was billed correctly.', approvals: [] },
    approvals: [{ approver: 'ops01', role: 'approver_ops', decision: 'approved', comment: '', decided_at: ago(870) }],
    required_approvals: ['approver_ops|approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, held: 0, reversed: 0 },
    reversal_requested: true,
  },
];

const audit: Record<string, unknown>[] = [
  { seq: 1042, at: ago(12), actor: 'partner01', actor_roles: ['partner_agent'], event: 'access_denied', outcome: 'denied', object_type: 'subscriber_bill', object_id: sub(1), detail: { reason: 'role' }, trace_id: trace(7) },
  { seq: 1041, at: ago(38), actor: 'care07', actor_roles: ['care_agent'], event: 'unmask', outcome: 'allowed', object_type: 'sub_token', object_id: sub(1), detail: { reason: 'Identity check call' }, trace_id: trace(6) },
  { seq: 1040, at: ago(40), actor: 'ops01', actor_roles: ['approver_ops'], event: 'approval_granted', outcome: 'allowed', object_type: 'adjustment', object_id: 'a1f1c0de-0000-4000-8000-00000000f001', detail: {}, trace_id: trace(5) },
  { seq: 1039, at: ago(61), actor: 'analyst01', actor_roles: ['ra_analyst'], event: 'approval_rejected', outcome: 'denied', object_type: 'adjustment', object_id: 'a1f1c0de-0000-4000-8000-00000000f001', detail: { reason: 'self_approval' }, trace_id: trace(4) },
  { seq: 1038, at: ago(95), actor: 'analyst01', actor_roles: ['ra_analyst'], event: 'adjustment_proposed', outcome: 'allowed', object_type: 'adjustment', object_id: 'a1f1c0de-0000-4000-8000-00000000f001', detail: { scope: 'bulk' }, trace_id: trace(3) },
  { seq: 1037, at: ago(130), actor: 'copilot', actor_roles: [], event: 'leakage_blocked', outcome: 'denied', object_type: 'llm_prompt', object_id: null, detail: { pattern: 'msisdn' }, trace_id: trace(2) },
  { seq: 1036, at: ago(200), actor: 'care07', actor_roles: ['care_agent'], event: 'access_denied', outcome: 'denied', object_type: 'subscriber_bill', object_id: sub(9, '03'), detail: { reason: 'circle' }, trace_id: trace(1) },
];

const llmWindow = { calls: 164, errors: 2, error_rate: 0.0122, input_tokens: 412300, output_tokens: 58100, cost_usd: 2.108, p50_latency_ms: 2140, p95_latency_ms: 6480 };
const metrics = () => ({
  generated_at: ago(0),
  pipeline: [
    { component: 'detector', last_event_time: ago(0.4), last_arrived_at: ago(0.2), records: 51240, errors: 0, updated_at: ago(0.2), lag_seconds: 11.0, idle_seconds: 12, error_rate: 0, last_error_at: null, failing: false },
    { component: 'loader', last_event_time: ago(0.2), last_arrived_at: ago(0.1), records: 71864, errors: 12, updated_at: ago(0.1), lag_seconds: 4.2, idle_seconds: 6, error_rate: 0.00017, last_error_at: ago(55), failing: false },
  ],
  api: { window_minutes: 60, requests: 2841, errors_5xx: 3, denied: 9, error_rate: 0.00106, p50_ms: 38, p95_ms: 412 },
  llm: {
    last_24h: llmWindow,
    all_time: { ...llmWindow, calls: 912, cost_usd: 11.42 },
    by_model: [{ model: 'fixture-model', calls: 912, input_tokens: 2210400, output_tokens: 301200, cost_usd: 11.42 }],
    copilot_turns_24h: 131,
    degraded_turns_24h: llmDown ? 7 : 0,
  },
  revenue: {
    // 取りすぎのうち INC-FX-0003 の 2,296 人分(₹199)は一括の補償で払い済み
    revenue_at_risk: { undercharged: 506485.5, overcharged: 4566690.0, total: 5073175.5, incidents: 4, overcharged_outstanding: 4566690.0 - 2296 * 199 },
    leakage_recovered: { undercharge_stopped: 88210.0, incidents: 2, credits_refunded: 199.0, credited_subscribers: 1, credits_paid: 2296 * 199 + 199, paid_items: 2297 },
    incidents_open: 4,
    incidents_by_status: { open: 3, confirmed: 1, mitigated: 1, closed: 1 },
    time_to_detect_seconds: { incidents: 6, median: 142, p95: 268 },
  },
  adjustments: { by_status: { proposed: 3, reconciled: 1 } },
  complaints: {
    days: 7, from: '2026-12-09', to: '2026-12-15', total: 412, previous_total: 160,
    by_day: [38, 41, 36, 44, 52, 88, 113].map((count, i) => ({ day: `2026-12-${String(9 + i).padStart(2, '0')}`, count })),
    by_circle: [{ circle: 'CIRCLE07', count: 141, previous: 32 }, { circle: 'CIRCLE03', count: 98, previous: 30 }, { circle: 'CIRCLE11', count: 61, previous: 25 }, { circle: 'CIRCLE02', count: 44, previous: 28 }, { circle: null, count: 12, previous: 9 }],
    by_plan: [{ plan: 'T-014', count: 236, previous: 41 }, { plan: 'T-007', count: 77, previous: 52 }, { plan: 'T-022', count: 31, previous: 29 }, { plan: null, count: 18, previous: 12 }],
  },
  security_24h: { 'access_denied:denied': 2, approval_granted: 1, 'leakage_blocked:denied': 1, unmask: 1 },
});

const citations = [
  { id: 'doc:T-007_v4:3.1', type: 'tariff_clause', label: 'Data pack 2GB costs ₹199, charged once per purchase.', source_ref: 'T-007_v4.pdf p.3 §4', doc_id: 'tariff:T-007:v4:c4' },
  { id: 'usage:FXREC-000184', type: 'usage', label: 'Usage record FXREC-000184', sub_token: sub(1) },
  { id: 'usage:FXREC-000185', type: 'usage', label: 'Usage record FXREC-000185', sub_token: sub(1) },
  { id: 'finding:FXFND-0031', type: 'finding', label: 'Finding DUPLICATE_CHARGE', ref_id: 'FXREC-000185', sub_token: sub(1) },
];
const turn = (answer: string, cites: unknown[], tools: string[], degraded = false) => ({
  session_id: crypto.randomUUID(),
  message_id: 1,
  answer,
  citations: cites,
  degraded,
  degraded_reason: degraded ? 'no_api_key' : null,
  abstained: false,
  blocked: false,
  tool_calls: tools.map((name) => ({ name, status: 'ok' })),
  // 答えたエージェントとモデル(ADR 0013)。インシデントの案件は収益保証の担当(強いモデル)
  agent: 'revenue_assurance',
  model: degraded ? null : 'gpt-6.1-sol',
  escalated: false,
});

let traceSeq = 100;
const json = (status: number, body: unknown): Response =>
  new Response(body === null ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', 'X-Trace-Id': trace(++traceSeq) } });
/** サーバーと同じエラーの形。 */
const fail = (status: number, code: string, message: string, fields?: { path: string; reason: string }[]): Response =>
  json(status, { error: { code, message, trace_id: trace(traceSeq + 1), ...(fields ? { fields } : {}) } });
const forbidden = () => fail(403, 'forbidden', 'forbidden');
const notFound = () => fail(404, 'not_found', 'not found');
const adjView = (a: Record<string, unknown>) => {
  const approvals = a.approvals as { role: string; decision: string }[];
  const have = approvals.filter((x) => x.decision === 'approved').map((x) => x.role);
  const { _items, _attention, _reversal, ...rest } = a;
  const rev = _reversal as { state: string; requested_by: string; reason: string; approvals: { role: string }[] } | undefined;
  const required = a.required_approvals as string[];
  return {
    ...rest,
    item_states: _items ?? a.item_states,
    item_issues: a.adjustment_id === 'a1f1c0de-0000-4000-8000-00000000f005' ? { failed: { ocs_not_found: 12, not_in_vault: 2 }, held: {} } : { failed: {}, held: {} },
    missing_approvals: a.status === 'proposed' ? required.filter((r) => !r.split('|').some((x) => have.includes(x))) : [],
    needs_attention: _attention === true,
    failure: null,
    reversal_requested: !!rev,
    reversal: rev
      ? {
          ...rev,
          required_approvals: required,
          missing_approvals: rev.state === 'approved' ? [] : required.filter((r) => !r.split('|').some((x) => rev.approvals.some((y) => y.role === x))),
        }
      : null,
  };
};
/** 対象の加入者(合成)。件数ぶん作り、上限で切る。 */
const adjItems = (a: Record<string, unknown>, limit: number) => {
  const st = (a._items ?? a.item_states) as { done: number; failed: number; pending: number };
  const n = Math.min(Number(a.subscriber_count ?? 0), limit);
  const each = Number(a.subscriber_count) ? Number(a.total_amount) / Number(a.subscriber_count) : 0;
  return Array.from({ length: n }, (_, i) => ({
    sub_token: `98XX-CIRCLE${String((i % 9) + 1).padStart(2, '0')}-SUB_FIXTURE${String.fromCharCode(65 + (i % 26))}${String(i).padStart(4, '0').replace(/\d/g, (d) => 'ABCDEFGHIJ'.charAt(Number(d)))}`,
    amount: Math.round(each * 100) / 100,
    batch_no: Math.floor(i / 500) + 1,
    state: a.status === 'proposed' || a.status === 'approved' ? 'pending' : i < st.failed ? 'failed' : i < st.failed + st.pending ? 'pending' : 'done',
    held_reason: null,
    failure: a.status !== 'proposed' && i < st.failed ? (i % 7 === 0 ? { reason: 'not_in_vault', http_status: null } : { reason: 'ocs_not_found', http_status: 404 }) : null,
  }));
};
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

let firstIncidentCall: number | null = null;
let llmDown = false;
// fx=live-stall: 最初のライブのつなぎは、切れずに黙って止まる(開いたままの画面がつなぎ直せるかを見る)
let liveStall = false;
let liveFirstAt: number | null = null;

/** 画面の確認用。?fx=llm-down で縮退、?fx=fast で待ち時間なし。 */
function flags(): { fast: boolean } {
  const q = typeof location !== 'undefined' ? location.search : '';
  if (q.includes('fx=llm-down')) llmDown = true;
  if (q.includes('fx=live-stall')) liveStall = true;
  return { fast: q.includes('fast') };
}

export const fixtureTransport: Transport = async (url, init) => {
  const { fast } = flags();
  const u = new URL(url);
  const path = u.pathname.replace(/^.*\/api\/v1/, '');
  if (path === '/live/stream') return liveStream(init.signal ?? undefined);
  const method = init.method ?? 'GET';
  const headers = (init.headers ?? {}) as Record<string, string>;
  const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
  await wait(fast ? 0 : 180);

  // 合成データなので、クイックログインは合言葉に何を入れても通る(本物は各環境の .secrets/demo.passphrase)
  if (path === '/auth/demo-users' && method === 'GET') {
    return json(200, { users: FIXTURE_USERS.map((u) => ({ user_id: u.user_id, display_name: u.display_name, roles: u.roles })) });
  }
  if ((path === '/auth/login' || path === '/auth/demo-login') && method === 'POST') {
    if (path === '/auth/demo-login' && !String(body.passphrase ?? '')) return fail(422, 'validation_error', 'invalid input', [{ path: 'body.passphrase', reason: 'missing' }]);
    const user = FIXTURE_USERS.find((x) => x.user_id === body.user_id);
    if (!user) return fail(401, 'invalid_credentials', 'invalid credentials');
    return json(200, { access_token: `fx.${user.user_id}`, token_type: 'Bearer', expires_at: ago(-480), user });
  }
  const auth = headers.Authorization ?? '';
  const me = FIXTURE_USERS.find((x) => auth === `Bearer fx.${x.user_id}`);
  if (!me) return fail(401, 'unauthenticated', 'login required');
  if (method !== 'GET' && !headers['Idempotency-Key']) return fail(400, 'idempotency_key_required', 'Idempotency-Key required');
  const is = (...roles: string[]) => roles.some((r) => me.roles.includes(r));
  let m: RegExpExecArray | null;

  if (path === '/auth/logout') return json(200, { ok: true });
  if (path === '/me') {
    // 役割ごとの上限(合成)。サーバーの adjustment_limit と同じ形
    const L = (role: string, action: string, kind: string, scope: string, per: number | null, total: number | null) => ({ role, action, kind, scope, max_per_subscriber: per, max_total: total });
    const limits = [
      L('care_agent', 'propose', 'credit', 'single', 500, 500),
      L('ra_analyst', 'propose', 'credit', 'bulk', 1000, 10_000_000),
      L('ra_analyst', 'propose', 'credit', 'single', 1000, 1000),
      L('ra_analyst', 'propose', 'tariff_rollback', 'bulk', null, null),
      L('ra_analyst', 'propose', 'settlement_hold', 'single', null, null),
      L('approver_ops', 'approve', 'credit', 'bulk', 1000, 5_000_000),
      L('approver_ops', 'approve', 'credit', 'single', 1000, 1000),
      L('approver_ops', 'approve', 'tariff_rollback', 'bulk', null, null),
      L('approver_ops', 'approve', 'settlement_hold', 'single', null, null),
      L('approver_finance', 'approve', 'credit', 'bulk', null, 3_000_000),
      L('approver_finance', 'approve', 'credit', 'single', null, 5000),
      L('approver_finance', 'approve', 'tariff_rollback', 'bulk', null, null),
      L('approver_finance', 'approve', 'settlement_hold', 'single', null, null),
    ].filter((l) => me.roles.includes(l.role));
    return json(200, { ...me, limits });
  }

  if (path === '/incidents') {
    if (!is('ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance')) return forbidden();
    // 最初の読み込みから 10 秒たつと、新しいインシデントが1件開く(行に光が通るのを確かめるため)。
    firstIncidentCall ??= Date.now();
    if (Date.now() - firstIncidentCall > 10_000 && !incidents.includes(lateIncident)) {
      const t = new Date().toISOString();
      Object.assign(lateIncident, { opened_at: t, first_alarm_at: t, updated_at: t });
      incidents.push(lateIncident);
    }
    // 状態(繰り返し可。省けば merged と cleared を除く)と担当で絞る。counts は担当の絞り込みだけを効かせる
    const want = u.searchParams.getAll('status');
    const who = u.searchParams.get('assignee');
    const unassigned = u.searchParams.get('unassigned') === 'true';
    const owned = incidents.filter((i) => (who ? i.assigned_to === who : unassigned ? !i.assigned_to : true));
    const counts: Record<string, number> = {};
    for (const i of owned) counts[String(i.status)] = (counts[String(i.status)] ?? 0) + 1;
    const listed = owned.filter((i) => (want.length ? want.includes('all') || want.includes(String(i.status)) : !['merged', 'cleared'].includes(String(i.status))));
    return json(200, {
      counts,
      items: listed.map((i) => {
        const causes = i.causes as { cause: string; score: number }[];
        const im = i.impact as Record<string, unknown>;
        const { causes: _c, confirmed_by: _b, ...rest } = i;
        // 是正の要約(手のかかる順にいちばん上)
        const live = adjustments.filter((a) => a.incident_id === i.incident_id && !['rejected', 'reversed'].includes(String(a.status)));
        const stateOf = (a: Record<string, unknown>) =>
          a._attention ? 'needs_attention' : a.status === 'failed' ? 'failed' : a._reversal ? 'reversal_pending' : a.status === 'proposed' ? 'proposed' : a.status === 'reconciled' ? 'done' : 'running';
        const ORDER = ['needs_attention', 'failed', 'reversal_pending', 'proposed', 'running', 'done'];
        const counts: Record<string, number> = {};
        live.forEach((a) => (counts[stateOf(a)] = (counts[stateOf(a)] ?? 0) + 1));
        const top = ORDER.find((k) => counts[k]);
        return {
          merged_into: null,
          remediation: top ? { counts, top } : null,
          ...rest,
          top_cause: causes[0] ? { cause: causes[0].cause, score: causes[0].score } : null,
          impact: { subscribers: im.subscribers, amount_over: im.amount_over, amount_under: im.amount_under, estimated: im.estimated },
        };
      }),
      total: listed.length,
      limit: 200,
      offset: 0,
    });
  }
  if (path === '/incidents/assignees') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const open = (u: string) => incidents.filter((i) => i.assigned_to === u && ['open', 'confirmed', 'mitigated'].includes(String(i.status))).length;
    return json(200, { items: [
      { user_id: 'analyst01', display_name: 'Priya Analyst', open_incidents: open('analyst01') },
      { user_id: 'analyst02', display_name: 'Karan Analyst', open_incidents: open('analyst02') + 2 },
      { user_id: 'fraud01', display_name: 'Sana Fraud', open_incidents: open('fraud01') + 1 },
    ] });
  }
  if ((m = /^\/incidents\/([^/]+)$/.exec(path))) {
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    return json(200, {
      ...inc,
      merged_into: null,
      alarms: alarmsFor(String(inc.incident_id)),
      adjustments: adjustments
        .filter((a) => a.incident_id === inc.incident_id)
        .map((a) => ({ adjustment_id: a.adjustment_id, kind: a.kind, scope: a.scope, status: a.status, subscriber_count: a.subscriber_count, total_amount: a.total_amount, requested_by: a.requested_by, created_at: a.created_at })),
      ...(is('fraud_investigator') ? { restricted_notes: null } : {}),
      complaints: complaintsFor(String(inc.incident_id)),
    });
  }
  if ((m = /^\/incidents\/([^/]+)\/impact$/.exec(path))) {
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    const im = inc.impact as { subscribers: number; amount_over: number; amount_under: number; by_circle: unknown[]; measured?: { subscribers: number; amount_under: number } };
    const liveSubs = im.measured?.subscribers ?? im.subscribers;
    return json(200, {
      incident_id: inc.incident_id,
      status: inc.status,
      stored: inc.impact,
      live: { subscribers: liveSubs, amount_over: im.amount_over, amount_under: im.measured?.amount_under ?? im.amount_under, findings: 9840, by_circle: im.by_circle },
      affected_total: liveSubs,
      top_subscribers: [1, 2, 3].map((n) => ({ sub_token: sub(n), circle: 'CIRCLE07', amount_over: im.amount_over ? 199 - n * 20 : 0, amount_under: im.amount_over ? 0 : 310 - n * 40, findings: 4 - n })),
      computed_at: new Date().toISOString(),
    });
  }
  if ((m = /^\/incidents\/([^/]+)\/assignee$/.exec(path)) && method === 'PUT') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    inc.assigned_to = body.user_id ?? null;
    inc.assigned_at = body.user_id ? new Date().toISOString() : null;
    return json(200, inc);
  }
  if ((m = /^\/incidents\/([^/]+)\/restricted-notes$/.exec(path)) && method === 'POST') {
    if (!is('fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    const prev = String(inc.restricted_notes ?? '');
    inc.restricted_notes = `${prev ? `${prev}\n\n` : ''}[${new Date().toISOString().slice(0, 16)}Z ${me.user_id}] ${String(body.text ?? '')}`;
    return json(200, { incident_id: inc.incident_id, restricted_notes: inc.restricted_notes });
  }
  if ((m = /^\/incidents\/([^/]+)\/confirm\/withdraw$/.exec(path))) {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    if (!inc.confirmed_cause) return fail(409, 'not_confirmed', 'not confirmed');
    inc.confirmed_cause = null;
    inc.confirmed_by = null;
    if (inc.status === 'confirmed') inc.status = 'open';
    return json(200, inc);
  }
  if ((m = /^\/incidents\/([^/]+)\/confirm$/.exec(path))) {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    inc.confirmed_cause = body.cause;
    inc.confirmed_by = me.user_id;
    inc.status = 'confirmed';
    return json(200, inc);
  }
  if (path === '/degree/tables') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    return json(200, degree);
  }
  if (path === '/tariffs/changes') return json(200, { days: 7, as_of: ago(0), changes: tariffChanges });
  if ((m = /^\/tariffs\/([^/]+)\/document$/.exec(path))) {
    const id = decodeURIComponent(m[1]!);
    const docs: Record<string, { name: string; versions: string[]; rate: number }> = {
      'T-014': { name: 'Data Saver 2GB', versions: ['2', '3'], rate: 0.1 },
      'T-007': { name: 'Smart Pack 199', versions: ['4'], rate: 0.25 },
      'T-022': { name: 'Roam Asia 7d', versions: ['4', '5'], rate: 0.5 },
    };
    const d = docs[id];
    if (!d) return notFound();
    const v = u.searchParams.get('version') ?? d.versions.at(-1)!;
    if (!d.versions.includes(v)) return notFound();
    const sec = (n: string, title: string, body: string, ref: string) => ({ doc_id: `tariff:${id}:v${v}:${n}`, title, body, source_ref: `${id}_v${v}.pdf ${ref}` });
    return json(200, {
      tariff_id: id, version: v, doc_version: v, name: d.name, effective_from: ago(60 * 24 * (d.versions.length - d.versions.indexOf(v)) * 10),
      source_doc: `${id}_v${v}.pdf`, circles: ['CIRCLE01', 'CIRCLE03', 'CIRCLE07'], pack_price: 199,
      rates: [
        { service: 'data', rating_group: 'default', unit: 'MB', unit_size: 1, price_per_unit: d.rate },
        { service: 'data', rating_group: 'zr-social', unit: 'MB', unit_size: 1, price_per_unit: 0 },
        { service: 'voice', rating_group: 'local', unit: 'sec', unit_size: 60, price_per_unit: 0.6 },
        { service: 'sms', rating_group: 'sms', unit: 'count', unit_size: 1, price_per_unit: 0.5 },
      ],
      zero_rated_groups: ['zr-social'],
      sections: [
        sec('rates', `${d.name} · rate table`, `Data ₹${d.rate.toFixed(2)}/MB after the pack allowance. Voice ₹0.60/min, billed per second. SMS ₹0.50 each.`, 'p.1 rate table'),
        sec('c2', `${d.name} · clause 2 · Allowance`, 'The pack includes 2 GB of data valid for 28 days from activation. Unused data does not carry over.', 'p.2 §2'),
        sec('c3', `${d.name} · clause 3 · Charging after the allowance`, `After the allowance, data is charged at ₹${d.rate.toFixed(2)} per MB in 10 KB steps. Social apps in the zr-social group are not charged.`, 'p.2 §3.1'),
        sec('c4', `${d.name} · clause 4 · Duplicate charges`, 'A pack charged more than once for the same activation is refunded to the main balance within 48 hours.', 'p.3 §4'),
      ],
      versions: d.versions.map((x, i) => ({ version: x, effective_from: ago(60 * 24 * (d.versions.length - i) * 10) })),
    });
  }

  if ((m = /^\/subscribers\/([^/]+)\/(bill|explain|recharges)$/.exec(path))) {
    const token = decodeURIComponent(m[1]!);
    if (!/^\d{2}XX-CIRCLE\d{2}-SUB_[A-Z2-7]{12}$/.test(token)) return fail(422, 'validation_error', 'invalid input', [{ path: 'path.sub_token', reason: 'string_pattern_mismatch' }]);
    if (m[2] !== 'recharges' && is('partner_agent', 'retail_agent')) return forbidden();
    if (is('care_agent') && me.circle && !token.includes(me.circle)) return forbidden();
    if (m[2] === 'recharges') {
      const rows = rechargeRows.filter((r) => !me.channel || r.channel === me.channel);
      return json(200, { sub_token: token, period: period(), total_amount: rows.reduce((t, r) => t + r.amount, 0), truncated: false, recharges: rows, ...(me.channel ? { channel: me.channel } : { findings: [] }) });
    }
    if (!/SUB_FIXTURE/.test(token)) return fail(404, 'not_found', 'no records');
    if (m[2] === 'bill') return json(200, billFor(token));
    await wait(fast ? 0 : 1200);
    const bill = billFor(token);
    const extra = { bill: { period: bill.period, totals: bill.totals, usage_summary: bill.usage_summary, findings: bill.findings } };
    // 一括の補償が覆っている加入者には、単発の補償を勧めない(サーバーの指示と同じ)
    const covered = (bill.credits ?? []).some((c) => c.live && c.scope === 'bulk');
    if (llmDown)
      return json(200, {
        ...turn('[Fallback] The language model is unavailable. Key facts from the records:\n• 1 duplicate charge finding (+₹199.00)\n• 2 usage records with the same start time and volume', citations.slice(1), ['get_subscriber_usage'], true),
        agent: 'billing_inquiry',
        ...extra,
      });
    return json(200, {
      ...turn(
        // モデルは Markdown で書く(太字と箇条書き)
        'Yesterday the **2GB data pack (₹199) was charged twice**.\n\n' +
          '- Two usage records have the same start time and volume and differ only in `record_id` [cite:usage:FXREC-000184] [cite:usage:FXREC-000185].\n' +
          '- The tariff charges this pack once per purchase [cite:doc:T-007_v4:3.1].\n' +
          '- The second charge was also flagged as a duplicate [cite:finding:FXFND-0031].\n\n' +
          (covered
            ? 'The ₹199.00 has already been refunded by the bulk credit for INC-FX-0003 (paid). No new credit is needed.'
            : 'Suggested action: a single ₹199.00 credit for the second charge. Propose it with Propose credit on this bill (needs approval).'),
        citations,
        ['get_subscriber_usage', 'get_recharge_history', 'lookup_tariff'],
      ),
      // 加入者の案件は請求の問い合わせの担当(速いモデル)。払い済みの人の答えは、引用の確かめに落ちて強いモデルで答え直した例
      agent: 'billing_inquiry',
      model: covered ? 'gpt-6.1-sol' : 'gpt-6-luna',
      escalated: covered,
      ...extra,
    });
  }
  if (path === '/unmask') {
    if (!me.entitlements.includes('unmask')) return forbidden();
    if (String(body.reason ?? '').trim().length < 10) return fail(422, 'validation_error', 'invalid input', [{ path: 'body.reason', reason: 'string_too_short' }]);
    return json(200, { token: body.token, kind: 'msisdn', value: 'SYNTHETIC-98XXXXXX01' });
  }

  if (path === '/adjustments' && method === 'GET') {
    if (!is('ra_analyst', 'care_agent', 'fraud_investigator', 'approver_ops', 'approver_finance')) return forbidden();
    const inc = u.searchParams.get('incident_id');
    return json(200, { items: adjustments.filter((a) => (!is('care_agent') || a.requested_by === me.user_id) && (!inc || a.incident_id === inc)).map(adjView), limit: 200, offset: 0 });
  }
  if (path === '/adjustments' && method === 'POST') {
    const scope = body.scope === 'bulk' ? 'bulk' : 'single';
    const kind = String(body.kind ?? 'credit');
    const inc = incidents.find((i) => i.incident_id === body.incident_id);
    const count = scope === 'bulk' ? ((inc?.impact as { subscribers?: number } | undefined)?.subscribers ?? 0) : kind === 'credit' ? 1 : 0;
    const a = {
      adjustment_id: crypto.randomUUID(),
      kind,
      scope,
      subscriber_count: kind === 'credit' ? count : 0,
      total_amount: kind === 'credit' ? (body.amount_mode === 'overcharged' ? Number((inc?.impact as { amount_over?: number } | undefined)?.amount_over ?? 0) : count * Number(body.amount ?? 0)) : 0,
      requested_by: me.user_id,
      approved_by: [],
      status: 'proposed',
      incident_id: body.incident_id ?? null,
      reason: body.reason,
      params: Object.fromEntries(['amount', 'amount_mode', 'tariff_id', 'to_version', 'partner_id', 'usage_date'].filter((k) => body[k] != null).map((k) => [k, body[k]])),
      evidence: body.evidence ?? [],
      rollback_plan: body.rollback_plan,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      executed_at: null,
      reconciliation: null,
      approvals: [],
      required_approvals: kind === 'tariff_rollback' || (kind === 'credit' && scope === 'bulk') ? ['approver_ops', 'approver_finance'] : ['approver_ops|approver_finance'],
      item_states: { pending: kind === 'credit' ? count : 0, done: 0, failed: 0, reversed: 0 },
      reversal_requested: false,
    };
    adjustments.unshift(a);
    return json(201, adjView(a));
  }
  if ((m = /^\/incidents\/([^/]+)\/close$/.exec(path)) && method === 'POST') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === m![1]);
    if (!inc) return notFound();
    if (String(body.note ?? '').trim().length < 10) return fail(422, 'validation_error', 'invalid input', [{ path: 'body.note', reason: 'string_too_short' }]);
    if (adjustments.some((x) => x.incident_id === inc.incident_id && ['proposed', 'approved', 'executed'].includes(String(x.status))))
      return fail(409, 'adjustment_in_progress', 'adjustment in progress');
    const from = inc.status;
    inc.status = 'closed';
    inc.closure = { closed_at: new Date().toISOString(), closed_by: me.user_id, resolution: from === 'mitigated' ? 'remediated' : 'no_action', note: String(body.note) };
    return json(200, inc);
  }
  if ((m = /^\/incidents\/([^/]+)\/merge$/.exec(path)) && method === 'POST') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === m![1]);
    const into = incidents.find((i) => i.incident_id === body.into);
    if (!inc || !into) return notFound();
    if (inc === into) return fail(422, 'validation_error', 'same incident');
    if (String(body.reason ?? '').trim().length < 10) return fail(422, 'validation_error', 'invalid input', [{ path: 'body.reason', reason: 'string_too_short' }]);
    if (![inc.status, into.status].every((st) => ['open', 'confirmed'].includes(String(st)))) return fail(409, 'illegal_transition', 'not mergeable');
    if (adjustments.some((x) => x.incident_id === inc.incident_id && ['proposed', 'approved', 'executed'].includes(String(x.status))))
      return fail(409, 'adjustment_in_progress', 'adjustment in progress');
    into.alarm_count = Number(into.alarm_count) + Number(inc.alarm_count);
    inc.status = 'merged';
    inc.merged_into = into.incident_id;
    inc.alarm_count = 0;
    return json(200, into);
  }
  if ((m = /^\/incidents\/([^/]+)\/split$/.exec(path)) && method === 'POST') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === m![1]);
    if (!inc) return notFound();
    if (String(body.reason ?? '').trim().length < 10) return fail(422, 'validation_error', 'invalid input', [{ path: 'body.reason', reason: 'string_too_short' }]);
    if (!['open', 'confirmed'].includes(String(inc.status))) return fail(409, 'illegal_transition', 'not splittable');
    const id = `INC-FX-${String(100 + incidents.length)}`;
    const dims = (body.dims ?? {}) as Record<string, string>;
    const t = new Date().toISOString();
    incidents.push({ ...inc, incident_id: id, status: 'open', title: `${inc.title} · ${Object.values(dims).join(' ') || String(body.control)}`, signature: Object.entries(dims).map(([column, value]) => ({ column, value })), alarm_count: 1, opened_at: t, updated_at: t, confirmed_cause: null, confirmed_by: null, assigned_to: null });
    inc.alarm_count = Math.max(1, Number(inc.alarm_count) - 1);
    return json(200, { from: inc, into: incidents.at(-1) });
  }
  // 全件をたどる一覧(合成)。並びはトークンの順で、after の次から limit 件
  const pageOf = <T extends { sub_token: string }>(all: T[]) => {
    const after = u.searchParams.get('after');
    const limit = Number(u.searchParams.get('limit') ?? 500);
    const start = after ? all.findIndex((x) => x.sub_token > after) : 0;
    const items = start < 0 ? [] : all.slice(start, start + limit);
    return { items, next_after: start >= 0 && start + limit < all.length ? items[items.length - 1]!.sub_token : null };
  };
  if ((m = /^\/incidents\/([^/]+)\/alarms$/.exec(path))) {
    if (!incidents.some((i) => i.incident_id === m![1])) return notFound();
    const all = (alarmsFor(m[1]!) as { alarm_id: string }[]).sort((x, y) => x.alarm_id.localeCompare(y.alarm_id));
    const after = u.searchParams.get('after');
    const limit = Number(u.searchParams.get('limit') ?? 200);
    const start = after ? all.findIndex((x) => x.alarm_id > after) : 0;
    const items = start < 0 ? [] : all.slice(start, start + limit);
    return json(200, { incident_id: m[1], total: all.length, items, next_after: start >= 0 && start + limit < all.length ? items[items.length - 1]!.alarm_id : null });
  }
  if ((m = /^\/incidents\/([^/]+)\/credit-preview$/.exec(path))) {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((x) => x.incident_id === m![1]);
    if (!inc) return notFound();
    const im = inc.impact as { subscribers: number; amount_over: number };
    const mode = u.searchParams.get('amount_mode') ?? 'overcharged';
    const amount = Number(u.searchParams.get('amount') ?? 0);
    if (mode === 'fixed' && !(amount > 0)) return fail(422, 'invalid_proposal', 'amount');
    if (!im.amount_over) return fail(422, 'no_affected_subscribers', 'none');
    // 取り漏れだけの加入者を除いた、取りすぎの加入者(合成: 影響の人数の 97%)。単発で払い済みの 12 人を差し引く
    const over = Math.round(im.subscribers * 0.97);
    const pay = over - 12;
    const total = mode === 'fixed' ? amount * pay : Math.round((im.amount_over * pay) / Math.max(1, im.subscribers));
    const overlapping = adjustments.filter((a) => a.incident_id === inc.incident_id && a.kind === 'credit' && a.scope === 'bulk' && !['rejected', 'reversed', 'failed'].includes(String(a.status))).map((a) => a.adjustment_id);
    return json(200, {
      incident_id: inc.incident_id, amount_mode: mode, amount: mode === 'fixed' ? amount : null,
      overcharged_subscribers: over, subscriber_count: pay, total_amount: total, max_per_subscriber: mode === 'fixed' ? amount : 199,
      netted: { subscribers: 12, amount: '1188.00', excluded: 0, against: [] },
      overlapping_adjustments: overlapping, within_my_limit: total <= 10_000_000, limit_reason: total <= 10_000_000 ? null : 'limit_exceeded',
    });
  }
  if ((m = /^\/incidents\/([^/]+)\/affected$/.exec(path))) {
    const inc = incidents.find((i) => i.incident_id === m![1]);
    if (!inc) return notFound();
    const im = inc.impact as { subscribers: number; amount_over: number; amount_under: number };
    const n = Math.min(im.subscribers, 20000);
    const all = Array.from({ length: n }, (_, i) => ({
      sub_token: `98XX-CIRCLE${String((i % 9) + 1).padStart(2, '0')}-SUB_FIXTURE${String(i).padStart(5, '0').replace(/\d/g, (d) => 'ABCDEFGHIJ'.charAt(Number(d)))}Q`,
      circle: `CIRCLE${String((i % 9) + 1).padStart(2, '0')}`,
      // 人ごとに額を散らす(平均は保つ)。額の順の読み方を確かめられるように
      amount_over: im.subscribers ? Math.round((im.amount_over / im.subscribers) * (0.4 + ((i * 7) % 13) / 10.8) * 100) / 100 : 0,
      amount_under: im.subscribers ? Math.round((im.amount_under / im.subscribers) * 100) / 100 : 0,
      findings: 1 + (i % 3),
    })).sort((x, y) => x.sub_token.localeCompare(y.sub_token));
    if (u.searchParams.get('order') === 'amount') {
      // 取りすぎの大きい順、同じ額はトークンの順。続きは(額, トークン)
      const byAmount = [...all].sort((x, y) => y.amount_over - x.amount_over || x.sub_token.localeCompare(y.sub_token));
      const after = u.searchParams.get('after');
      const afterAmount = Number(u.searchParams.get('after_amount'));
      const limit = Number(u.searchParams.get('limit') ?? 500);
      const start = after ? byAmount.findIndex((x) => x.amount_over < afterAmount || (x.amount_over === afterAmount && x.sub_token > after)) : 0;
      const items = start < 0 ? [] : byAmount.slice(start, start + limit);
      const more = start >= 0 && start + limit < byAmount.length;
      return json(200, { incident_id: inc.incident_id, status: inc.status, total: im.subscribers, order: 'amount', items, next_after: more ? items.at(-1)!.sub_token : null, next_after_amount: more ? items.at(-1)!.amount_over : null });
    }
    return json(200, { incident_id: inc.incident_id, status: inc.status, total: im.subscribers, ...pageOf(all) });
  }
  if ((m = /^\/adjustments\/([^/]+)\/items$/.exec(path))) {
    const a = adjustments.find((x) => x.adjustment_id === m![1]);
    if (!a) return notFound();
    const state = u.searchParams.get('state');
    const all = adjItems(a, 20000)
      .filter((x) => !state || x.state === state)
      .sort((x, y) => x.sub_token.localeCompare(y.sub_token));
    return json(200, { adjustment_id: a.adjustment_id, subscriber_count: a.subscriber_count, item_states: adjView(a).item_states, ...pageOf(all) });
  }
  if ((m = /^\/ops\/traces\/([0-9a-f]{32})$/.exec(path))) {
    if (!is('ra_analyst', 'security_admin')) return forbidden();
    const t0 = Date.now() - 60_000;
    const at = (ms: number) => new Date(t0 + ms).toISOString();
    return json(200, {
      trace_id: m[1],
      spans: [
        { span_id: 's1', parent: null, name: 'api POST /adjustments', started_at: at(0), duration_ms: 182, attrs: {} },
        { span_id: 's2', parent: 's1', name: 'adjust.propose', started_at: at(6), duration_ms: 141, attrs: {} },
        { span_id: 's3', parent: 's2', name: 'analytics.affected_subscribers', started_at: at(12), duration_ms: 96, attrs: {} },
        { span_id: 's4', parent: 's1', name: 'audit.write', started_at: at(150), duration_ms: 9, attrs: {} },
      ],
      audit: null,
      llm_calls: [],
    });
  }
  if ((m = /^\/adjustments\/([^/]+)$/.exec(path)) && method === 'GET') {
    const a = adjustments.find((x) => x.adjustment_id === m![1]);
    if (!a) return notFound();
    return json(200, { ...adjView(a), items: adjItems(a, Number(u.searchParams.get('items') ?? 100)) });
  }
  if ((m = /^\/adjustments\/([^/]+)\/(reverse\/approve|reverse\/reject|retry)$/.exec(path))) {
    const a = adjustments.find((x) => x.adjustment_id === m![1]);
    if (!a) return notFound();
    if (!is('approver_ops', 'approver_finance')) return forbidden();
    const rev = a._reversal as { state: string; requested_by: string; approvals: Record<string, unknown>[] } | undefined;
    if (m[2] === 'retry') {
      const st = a._items as { done: number; failed: number; pending: number; reversed: number };
      a._items = { ...st, done: st.done + st.failed, failed: 0 };
      delete a._attention;
      a.status = 'reconciled';
      a.reconciliation = { clean: true, items_done: st.done + st.failed, items_failed: 0, amount_credited: a.total_amount, mismatched: 0 };
    } else {
      if (!rev || rev.requested_by === me.user_id) return forbidden();
      if (m[2] === 'reverse/reject') {
        delete a._reversal;
        a.reversal_requested = false;
      } else {
        const role = me.roles.find((r) => r.startsWith('approver_'))!;
        rev.approvals.push({ approver: me.user_id, role, decision: 'approved', comment: String(body.comment ?? ''), decided_at: new Date().toISOString() });
        if ((a.required_approvals as string[]).every((r) => r.split('|').some((x) => rev.approvals.some((y) => y.role === x)))) {
          delete a._reversal;
          a.status = 'reversed';
          a._items = { pending: 0, done: 0, failed: 0, reversed: Number(a.subscriber_count) };
        }
      }
    }
    a.updated_at = new Date().toISOString();
    return json(m[2] === 'retry' ? 202 : 200, adjView(a));
  }
  if ((m = /^\/adjustments\/([^/]+)\/(approve|reject|reverse)$/.exec(path))) {
    const a = adjustments.find((x) => x.adjustment_id === m![1]);
    if (!a) return notFound();
    if (m[2] === 'reverse') {
      if (!is('ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance')) return forbidden();
      if (a._reversal) return fail(409, 'reversal_in_progress', 'reversal in progress');
      a._reversal = { state: 'requested', requested_by: me.user_id, reason: String(body.reason ?? ''), approvals: [] };
      a.reversal_requested = true;
      a.updated_at = new Date().toISOString();
      return json(202, adjView(a));
    }
    if (!is('approver_ops', 'approver_finance') || a.requested_by === me.user_id) return forbidden();
    const approvals = a.approvals as Record<string, unknown>[];
    if (false) {
      /* 取り消しは上で扱う */
    }
    else {
      const role = me.roles.find((r) => r.startsWith('approver_'))!;
      approvals.push({ approver: me.user_id, role, decision: m[2] === 'approve' ? 'approved' : 'rejected', comment: String(body.comment ?? ''), decided_at: new Date().toISOString() });
      if (m[2] === 'reject') a.status = 'rejected';
      else {
        (a.approved_by as string[]).push(me.user_id);
        const done = new Set(approvals.filter((x) => x.decision === 'approved').map((x) => x.role));
        if ((a.required_approvals as string[]).every((r) => r.split('|').some((x) => done.has(x)))) {
          a.status = 'reconciled';
          a.executed_at = new Date().toISOString();
          a.reconciliation = { requested: a.subscriber_count, done: a.subscriber_count, failed: 0, amount_done: a.total_amount };
        }
      }
    }
    a.updated_at = new Date().toISOString();
    return json(m[2] === 'reverse' ? 202 : 200, adjView(a));
  }

  if (path === '/copilot/sessions') {
    if (body.scope_type === 'incident' && !is('ra_analyst', 'fraud_investigator')) return forbidden();
    return json(201, { session_id: crypto.randomUUID(), scope_type: body.scope_type, scope_id: body.scope_id, created_at: ago(0), llm_available: !llmDown });
  }
  if (/^\/copilot\/sessions\/[^/]+\/messages$/.test(path)) {
    if (typeof body.message !== 'string' || !body.message) return fail(422, 'validation_error', 'invalid input', [{ path: 'body.message', reason: 'missing' }]);
    await wait(fast ? 0 : 2600);
    // 相手先・販売店の窓口: 利用の履歴と位置の道具は断られ、チャージのことだけを答える(サーバーの権限と同じ)
    if (is('partner_agent', 'retail_agent'))
      return json(200, {
        ...turn('Usage history and location are not available to your role. I can only check recharges for this subscriber.', [], []),
        agent: 'billing_inquiry',
        model: 'gpt-6-luna',
        tool_calls: [{ name: 'get_usage_summary', status: 'denied' }, { name: 'get_recharge_history', status: 'ok' }],
      });
    if (llmDown)
      return json(
        200,
        turn(
          '[Fallback] The language model is unavailable. From the records: 164 alarms, 82,140 subscribers affected, ₹4,107,000.00 overcharged.',
          [{ id: 'incident:INC-FX-0001', type: 'incident', label: 'T-014 data charged above tariff' }],
          ['get_incident_status'],
          true,
        ),
      );
    return json(
      200,
      turn(
        'The most likely cause is the tariff config (score 0.86). T-014 config v37 was released 6 minutes before the first alarm [cite:tariff-change:41], and every rating mismatch since then falls in the T-014 default rating group. The tariff says ₹0.10/MB but ₹0.25/MB was charged [cite:doc:T-014_v3:3.1]. 82,140 subscribers are affected, ₹4,107,000.00 overcharged.',
        [
          { id: 'doc:T-014_v3:3.1', type: 'tariff_clause', label: 'Data rate ₹0.10/MB.', source_ref: 'T-014_v3.pdf p.2 §3.1', doc_id: 'tariff:T-014:v3:c3' },
          { id: 'incident:INC-FX-0001', type: 'incident', label: 'T-014 data charged above tariff' },
          { id: 'tariff-change:41', type: 'tariff_change', label: 'T-014 config_release v37', source_ref: 'NE_FIXTUREACHGB' },
        ],
        ['get_incident_status', 'lookup_tariff', 'get_tariff_changes'],
      ),
    );
  }

  if (path === '/search') {
    if (!is('ra_analyst', 'fraud_investigator', 'care_agent')) return forbidden();
    const all = [
      { doc_id: 'tariff:T-014:v3:c3', kind: 'tariff_clause', title: 'T-014 Data Saver 2GB — 3.1 Data rate', snippet: 'Data rate ₹0.10/MB. No zero-rated group.', plan: 'T-014', circle: null, doc_date: '2026-12-08', source_ref: 'T-014_v3.pdf p.2 §3.1', score: 0.91 },
      { doc_id: 'incident:INC-FX-0003', kind: 'incident', title: '₹199 pack charged twice', snippet: 'Records identical except record_id. Cause: mediation.', plan: 'T-007', circle: 'CIRCLE07', doc_date: '2026-12-13', source_ref: 'INC-FX-0003', score: 0.74 },
      { doc_id: 'complaint:FXCMP-0412', kind: 'complaint', title: 'Data charges too high', snippet: 'Data balance draining fast since this morning. 98XX-CIRCLE07-SUB_FIXTUREAAAAB', plan: 'T-014', circle: 'CIRCLE07', doc_date: '2026-12-14', source_ref: 'FXCMP-0412', score: 0.62 },
    ];
    const kind = u.searchParams.get('kind');
    return json(200, { mode: llmDown ? 'keyword' : 'hybrid', results: all.filter((d) => (!kind || d.kind === kind) && (!is('care_agent') || d.kind !== 'incident')) });
  }

  if (path === '/audit') {
    if (!is('security_admin')) return forbidden();
    const ev = u.searchParams.get('event');
    const tr = u.searchParams.get('trace_id');
    return json(200, { items: audit.filter((a) => (!ev || a.event === ev) && (!tr || a.trace_id === tr)), next_before_seq: null });
  }
  if (path === '/audit/verify') {
    if (!is('security_admin')) return forbidden();
    return json(200, { ok: true, rows: 1042, broken_at_seq: null, head_hash: 'f1c7' });
  }
  if (path === '/ops/metrics') {
    if (!is('ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance', 'security_admin')) return forbidden();
    return json(200, metrics());
  }
  return notFound();
};

// ライブの流れ(合成)。本物の出方のくせに合わせる: 届いた・隠したは取り込みのチェックポイント(10 秒)ごとの塊、
// ストアへは途切れず、検知・アラーム・インシデントは検査のチェックポイント(60 秒)ごとの塊。要約は 2 秒ごと。
// seq は流れ全体で増える番号(本物と同じく、つなぎ直しても続きから)
let liveSeq = 1000;
// 今日の累計の作り物: 朝からずっと流れていた体で始める(開くたびに 0 から始まらない)
const liveTotals = { files: 48_211, rows: 240_917_334, findings: 18_402, alarms: 233, incidents: 9 };

function liveStream(signal?: AbortSignal): Response {
  const enc = new TextEncoder();
  let fileNo = 341;
  const gws = ['med-gw-01', 'med-gw-02', 'med-gw-03', 'med-gw-04'];
  const pendingStore: { file: string; count: number; rejected: number }[] = [];
  const timers: ReturnType<typeof setInterval>[] = [];
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      // 開いた直後のつなぎ(開発の StrictMode では2回つなぐので、最初の 1 秒のもの)だけ黙る
      liveFirstAt ??= Date.now();
      const silent = liveStall && Date.now() - liveFirstAt < 1000;
      const send = (o: unknown) => {
        if (!silent) controller.enqueue(enc.encode(`${JSON.stringify(o)}\n`));
      };
      // per_min は、本物と同じく直近 60 秒に出した出来事から数える(検知は件数)
      const recent: { stage: string; at: number; w: number; rows: number }[] = [];
      const ev = (o: Record<string, unknown>) => {
        recent.push({ stage: String(o.stage), at: Date.now(), w: o.stage === 'detected' ? Number(o.count ?? 0) : 1, rows: Number(o.count ?? 0) });
        // 今日の累計(本物はサーバーが業務の DB に持つ。どの画面にも同じ数)
        if (o.stage === 'stored') {
          liveTotals.files += 1;
          liveTotals.rows += Number(o.count ?? 0);
        } else if (o.stage === 'detected') liveTotals.findings += Number(o.count ?? 0);
        else if (o.stage === 'alarm' && o.state === 'opened') liveTotals.alarms += 1;
        else if (o.stage === 'incident') liveTotals.incidents += 1;
        send({ type: 'event', seq: liveSeq++, t: new Date().toISOString(), ...o });
      };
      const perMin = (stage: string, key: 'w' | 'rows' = 'w') => {
        while (recent.length && Date.now() - recent[0]!.at > 60_000) recent.shift();
        return recent.filter((x) => x.stage === stage).reduce((t, x) => t + x[key], 0);
      };
      const intakeBatch = () => {
        for (let i = 0; i < 40; i++) {
          const file = `USG_${gws[i % gws.length]}_20261216_${String(fileNo++).padStart(6, '0')}.csv`;
          const count = 5000;
          const rejected = i % 17 === 5 ? 2 : 0;
          ev({ stage: 'arrived', file, count: null });
          ev({ stage: 'masked', file, count, rejected });
          pendingStore.push({ file, count, rejected });
        }
      };
      const store = () => {
        for (const f of pendingStore.splice(0, 4)) ev({ stage: 'stored', file: f.file, count: f.count - f.rejected, expected: f.count - f.rejected });
      };
      const checks = () => {
        ev({ stage: 'detected', control: 'RATING_MISMATCH', count: 3, file: `USG_med-gw-02_20261216_${String(fileNo - 7).padStart(6, '0')}.csv` });
        ev({ stage: 'detected', control: 'DUPLICATE_CHARGE', count: 1, file: null });
        ev({ stage: 'alarm', alarm_id: `ALM-${liveSeq}`, control: 'RATING_MISMATCH', state: 'opened' });
        ev({ stage: 'incident', incident_id: 'INC-FX-0001', title: 'T-014 data charged above tariff' });
      };
      const summary = () =>
        send({
          type: 'summary',
          t: new Date().toISOString(),
          stages: {
            arrived: { per_min: perMin('arrived'), waiting: 0, oldest_wait_s: 0 },
            masked: { per_min: perMin('masked'), waiting: 0, oldest_wait_s: 0, rows_per_min: perMin('masked', 'rows') },
            stored: { per_min: perMin('stored'), waiting: pendingStore.length, oldest_wait_s: pendingStore.length ? 4 : 0, rows_per_min: perMin('stored', 'rows') },
            detected: { per_min: perMin('detected'), waiting: 0, oldest_wait_s: 0 },
            alarm: { per_min: perMin('alarm'), waiting: 0, oldest_wait_s: 0 },
            incident: { per_min: perMin('incident'), waiting: 0, oldest_wait_s: 0 },
          },
          totals: { since: `${new Date().toISOString().slice(0, 10)}T00:00:00Z`, ...liveTotals },
        });
      // つないだ直後に、直近の分を少し流す(画面が空で始まらないように)
      summary();
      intakeBatch();
      store();
      checks();
      timers.push(setInterval(intakeBatch, 10_000), setInterval(store, 1_000), setInterval(checks, 60_000), setInterval(summary, 2_000));
      signal?.addEventListener('abort', () => {
        timers.forEach(clearInterval);
        try {
          controller.close();
        } catch {
          // 閉じ済み
        }
      });
    },
    cancel() {
      timers.forEach(clearInterval);
    },
  });
  return new Response(body, { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } });
}
