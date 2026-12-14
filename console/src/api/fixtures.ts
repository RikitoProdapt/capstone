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
  { user_id: 'analyst01', display_name: '分析 太郎(合成)', roles: ['ra_analyst'], entitlements: [], circle: null, channel: null },
  { user_id: 'care07', display_name: '対応 花子(合成)', roles: ['care_agent'], entitlements: ['unmask'], circle: 'CIRCLE07', channel: null },
  { user_id: 'ops01', display_name: '運用 一郎(合成)', roles: ['approver_ops'], entitlements: [], circle: null, channel: null },
  { user_id: 'fin01', display_name: '財務 恵(合成)', roles: ['approver_finance'], entitlements: [], circle: null, channel: null },
  { user_id: 'partner01', display_name: '窓口 次郎(合成)', roles: ['partner_agent'], entitlements: [], circle: null, channel: 'partner' },
  { user_id: 'secadmin', display_name: '監査 守(合成)', roles: ['security_admin'], entitlements: [], circle: null, channel: null },
];

const incidents: Record<string, unknown>[] = [
  {
    incident_id: 'INC-FX-0001',
    status: 'open',
    title: 'T-014 のデータ課金が料金表より高い',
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
          { kind: 'log', strength: 0.8, text: 'T-014 の設定 v37 が最初のアラームの 6 分前に配布された(TARIFF_RELEASE T-014 v37)', alarm_ids: ['a', 'b'] },
          { kind: 'alarm', strength: 0.8, text: '料金の不一致 158 件がすべて T-014・default に集まる(ALM-FX-A1)', alarm_ids: ['a', 'b'] },
          { kind: 'tariff_clause', strength: 0.8, text: '文書 T-014 v3 の単価 ₹0.10/MB に対し、課金は ₹0.25/MB(T-014_v3.pdf p.2 §3.1)', alarm_ids: ['a', 'b'] },
        ],
      },
      {
        cause: 'mediation',
        score: 0.09,
        evidence: [{ kind: 'log', strength: 0.8, text: '同じ時間帯に中継の入出力差はない(FILE_CLOSE)', alarm_ids: ['a', 'b'] }],
      },
      { cause: 'fraud', score: 0.03, evidence: [{ kind: 'alarm', strength: 0.2, text: '加入者ごとの利用量はふだんの範囲', alarm_ids: [] }] },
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
    title: '装置 NE_FIXTUREMEDA の利用記録が届いていない',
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
          { kind: 'file', strength: 0.8, text: 'ファイル連番 000412〜000419 が欠けている(USG_med-fx_20261214_000420.dat)', alarm_ids: ['a', 'b'] },
          { kind: 'log', strength: 0.8, text: 'FILE_CLOSE で records_in 5,210 に対し records_out 3,980(FILE_CLOSE seq=000411)', alarm_ids: ['a', 'b'] },
          { kind: 'alarm', strength: 0.8, text: 'この装置の件数がふだんの最小を下回る(いま 1,120、ふだん 4,800〜5,600)(ALM-FX-B3)', alarm_ids: ['a', 'b'] },
        ],
      },
      { cause: 'partner', score: 0.12, evidence: [{ kind: 'alarm', strength: 0.2, text: 'ローミングの精算は一致している', alarm_ids: [] }] },
    ],
    impact: {
      subscribers: 12480,
      amount_over: 0,
      amount_under: 386400.5,
      estimated: true,
      measured: { subscribers: 3120, amount_over: 0, amount_under: 96600.5, findings: 4012 },
      estimate: { subscribers: 9360, amount_under: 289800, missing_records: 4090, basis: 'usual_median - now', slices: [] },
      by_circle: [
        { circle: 'CIRCLE04', subscribers: 8100, amount_over: 0, amount_under: 251100.5 },
        { circle: 'CIRCLE09', subscribers: 4380, amount_over: 0, amount_under: 135300 },
      ],
    },
    confirmed_cause: null,
    confirmed_by: null,
  },
  {
    incident_id: 'INC-FX-0003',
    status: 'confirmed',
    title: 'パック ₹199 の二重引き落とし',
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
          { kind: 'alarm', strength: 0.8, text: '同じ加入者・開始時刻・量で record_id だけが違う記録が 2,310 組(ALM-FX-C1)', alarm_ids: ['a', 'b'] },
          { kind: 'file', strength: 0.8, text: '再送ではない(record_id が別)。同じファイルが 2 つの装置から届いた(USG_med-fx2_20261213_000088.csv)', alarm_ids: ['a', 'b'] },
        ],
      },
      { cause: 'tariff', score: 0.21, evidence: [{ kind: 'alarm', strength: 0.2, text: 'この期間に T-007 の変更はない', alarm_ids: [] }] },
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
    title: '相手先 P-031 のローミング精算が合わない',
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
          { kind: 'settlement', strength: 0.8, text: '相手先の件数 18,420 に対し、こちらの合計は 17,105(STL_P-031_20261213.csv)', alarm_ids: ['a', 'b'] },
          { kind: 'log', strength: 0.8, text: 'PARTNER_SYNC が 3 回続けて失敗(PARTNER_SYNC status=timeout)', alarm_ids: ['a', 'b'] },
        ],
      },
      { cause: 'tariff', score: 0.18, evidence: [{ kind: 'tariff_clause', strength: 0.8, text: 'roam-data の単価変更(T-022 v5)が 2 日前にある(T-022_v5.pdf p.4 §5.2)', alarm_ids: ['a', 'b'] }] },
    ],
    impact: {
      subscribers: 1315,
      amount_over: 0,
      amount_under: 98625.0,
      estimated: false,
      by_circle: [
        { circle: 'CIRCLE01', subscribers: 870, amount_over: 0, amount_under: 65250 },
        { circle: 'CIRCLE07', subscribers: 445, amount_over: 0, amount_under: 33375 },
      ],
    },
    confirmed_cause: null,
    confirmed_by: null,
  },
];

const lateIncident = {
  incident_id: 'INC-FX-0005',
  status: 'open',
  title: 'セル群 C-118 で 0 円課金のデータ量が増えている',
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
        { kind: 'alarm', strength: 0.8, text: 'zr-social の量がふだんの最大の 6.2 倍。加入者 38 件に集中(ALM-FX-E1)', alarm_ids: ['a', 'b'] },
        { kind: 'usage', strength: 0.8, text: '同じ端末トークンから複数の加入者(IMEI_FIXTUREAAAE)', alarm_ids: ['a', 'b'] },
      ],
    },
    { cause: 'tariff', score: 0.27, evidence: [{ kind: 'tariff_clause', strength: 0.8, text: 'T-019 は zr-social を 0 円にしている(正当な利用の可能性)(T-019_v2.pdf p.3 §4.1)', alarm_ids: ['a', 'b'] }] },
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
  return [
    {
      ...base,
      alarm_id: `${id}-A1`,
      side: 'definite',
      control: id.endsWith('2') ? 'FILE_SEQUENCE_GAP' : id.endsWith('3') ? 'DUPLICATE_CHARGE' : id.endsWith('4') ? 'SETTLEMENT_MISMATCH' : id.endsWith('5') ? 'INVALID_ZERO_RATING' : 'RATING_MISMATCH',
      bucket_start: ago(180),
      count: 4210,
      amount_over: over ? impact.amount_over * 0.42 : 0,
      amount_under: over ? 0 : impact.amount_under * 0.42,
      subscribers: Math.round(impact.subscribers * 0.4),
      first_event_time: ago(196),
      last_event_time: ago(121),
      sample_refs: ['FXREC-000184', 'FXREC-000185', 'FXREC-000201'],
      degree: null,
    },
    {
      ...base,
      alarm_id: `${id}-A2`,
      side: 'definite',
      control: id.endsWith('2') ? 'MEDIATION_IN_OUT_DIFF' : 'RATING_MISMATCH',
      bucket_start: ago(120),
      count: 5630,
      amount_over: over ? impact.amount_over * 0.58 : 0,
      amount_under: over ? 0 : impact.amount_under * 0.58,
      subscribers: Math.round(impact.subscribers * 0.6),
      first_event_time: ago(120),
      last_event_time: ago(61),
      sample_refs: ['FXREC-000412', 'FXREC-000413'],
      degree: null,
    },
    {
      ...base,
      alarm_id: `${id}-D1`,
      side: 'degree',
      control: 'VOLUME_SHIFT',
      bucket_start: ago(60),
      count: 1,
      subscribers: 0,
      first_event_time: ago(60),
      last_event_time: ago(3),
      sample_refs: [],
      degree: {
        measure: over ? 'amount' : 'count',
        now: over ? 412800 : 1120,
        usual_median: over ? 168400 : 5210,
        usual_min: over ? 151000 : 4800,
        usual_max: over ? 183900 : 5600,
        share: 0.81,
        path: inc.signature,
        observations: 3,
      },
    },
  ];
}

const ranking = {
  window_end: ago(0),
  computed_at: ago(0),
  entries: [
    { measure: 'amount', column_name: 'tariff_id', value: 'T-014', now: 412800, usual_median: 168400, usual_min: 151000, usual_max: 183900, out_of_range: true, diff: 244400, share: 0.81 },
    { measure: 'amount', column_name: 'service', value: 'data', now: 1284000, usual_median: 1051000, usual_min: 980000, usual_max: 1320000, out_of_range: false, diff: 233000, share: 0.77 },
    { measure: 'amount', column_name: 'circle', value: 'CIRCLE07', now: 498200, usual_median: 402100, usual_min: 371000, usual_max: 455000, out_of_range: true, diff: 96100, share: 0.32 },
    { measure: 'amount', column_name: 'circle', value: 'CIRCLE03', now: 366300, usual_median: 291800, usual_min: 262000, usual_max: 371000, out_of_range: false, diff: 74500, share: 0.25 },
    { measure: 'amount', column_name: 'partner_id', value: 'P-031', now: 30800, usual_median: 52400, usual_min: 44100, usual_max: 61300, out_of_range: true, diff: -21600, share: -0.07 },
    { measure: 'amount', column_name: 'service', value: 'voice', now: 612300, usual_median: 618900, usual_min: 570000, usual_max: 661000, out_of_range: false, diff: -6600, share: -0.02 },
    { measure: 'count', column_name: 'ne_token', value: 'NE_FIXTUREMEDA', now: 1120, usual_median: 5210, usual_min: 4800, usual_max: 5600, out_of_range: true, diff: -4090, share: 0.74 },
    { measure: 'count', column_name: 'format', value: 'fw', now: 9840, usual_median: 13900, usual_min: 12600, usual_max: 15100, out_of_range: true, diff: -4060, share: 0.73 },
    { measure: 'count', column_name: 'circle', value: 'CIRCLE04', now: 6210, usual_median: 8950, usual_min: 8100, usual_max: 9700, out_of_range: true, diff: -2740, share: 0.5 },
    { measure: 'count', column_name: 'service', value: 'sms', now: 4020, usual_median: 4110, usual_min: 3700, usual_max: 4600, out_of_range: false, diff: -90, share: 0.02 },
    { measure: 'quantity', column_name: 'cell_cluster', value: 'C-118', now: 9120000, usual_median: 1310000, usual_min: 990000, usual_max: 1470000, out_of_range: true, diff: 7810000, share: 0.66 },
    { measure: 'quantity', column_name: 'rating_group', value: 'zr-social', now: 21400000, usual_median: 12900000, usual_min: 11000000, usual_max: 22800000, out_of_range: false, diff: 8500000, share: 0.72 },
    { measure: 'quantity', column_name: 'tariff_id', value: 'T-019', now: 15800000, usual_median: 12200000, usual_min: 10400000, usual_max: 16900000, out_of_range: false, diff: 3600000, share: 0.3 },
    { measure: 'lag', column_name: 'ne_token', value: 'NE_FIXTUREMEDA', now: 1840, usual_median: 95, usual_min: 60, usual_max: 210, out_of_range: true, diff: 1745, share: 0.9 },
    { measure: 'lag', column_name: 'format', value: 'csv', now: 88, usual_median: 81, usual_min: 55, usual_max: 140, out_of_range: false, diff: 7, share: 0.01 },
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
    reason: 'T-014 の設定 v37 による取りすぎ。1 加入者あたり ₹50 を返す。',
    params: { amount_mode: 'fixed', amount: 50 },
    evidence: [
      { type: 'incident', ref: 'INC-FX-0001', note: '料金の不一致 158 件、対象 82,140 加入者' },
      { type: 'tariff_clause', ref: 'T-014_v3.pdf p.2 §3.1', note: '文書の単価 ₹0.10/MB' },
    ],
    rollback_plan: '補償ごとに OCS の取り消しを呼ぶ。バッチ単位で照合し、差があれば止める。',
    created_at: ago(95),
    updated_at: ago(40),
    executed_at: null,
    reconciliation: null,
    approvals: [{ approver: 'ops01', role: 'approver_ops', decision: 'approved', comment: '根拠を確かめた', decided_at: ago(40) }],
    required_approvals: ['approver_ops', 'approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, reversed: 0 },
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
    reason: 'T-014 の設定を v36 に戻す。',
    params: { tariff_id: 'T-014', to_version: 'v36' },
    evidence: [{ type: 'log', ref: 'TARIFF_RELEASE T-014 v37', note: 'v37 の配布の 6 分後から不一致が始まった' }],
    rollback_plan: '問題があれば v37 を配布し直す。',
    created_at: ago(120),
    updated_at: ago(120),
    executed_at: null,
    reconciliation: null,
    approvals: [],
    required_approvals: ['approver_ops', 'approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, reversed: 0 },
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
    reason: '₹199 の二重引き落としを返す。',
    params: { sub_token: sub(1) },
    evidence: [{ type: 'finding', ref: 'FXFND-0031', note: '二重課金の検査結果' }],
    rollback_plan: 'OCS の取り消しを呼ぶ。',
    created_at: ago(520),
    updated_at: ago(470),
    executed_at: ago(480),
    reconciliation: { clean: true, items_done: 1, items_failed: 0, amount_credited: 199.0, mismatched: 0 },
    _items: { pending: 0, done: 1, failed: 0, reversed: 0 },
    approvals: [{ approver: 'ops01', role: 'approver_ops', decision: 'approved', comment: '', decided_at: ago(490) }],
    required_approvals: ['approver_ops|approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, reversed: 0 },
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
    reason: 'P-031 の 12-13 分の精算を保留する。',
    params: { partner_id: 'P-031', usage_date: '2026-12-13' },
    evidence: [{ type: 'settlement', ref: 'STL_P-031_20261213.csv', note: '件数の差 1,315' }],
    rollback_plan: '保留を外す。',
    created_at: ago(300),
    updated_at: ago(300),
    executed_at: null,
    reconciliation: null,
    approvals: [],
    required_approvals: ['approver_ops|approver_finance'],
    item_states: { pending: 0, done: 0, failed: 0, reversed: 0 },
    reversal_requested: false,
  },
];

const audit: Record<string, unknown>[] = [
  { seq: 1042, at: ago(12), actor: 'partner01', actor_roles: ['partner_agent'], event: 'access_denied', outcome: 'denied', object_type: 'subscriber_bill', object_id: sub(1), detail: { reason: 'role' }, trace_id: trace(7) },
  { seq: 1041, at: ago(38), actor: 'care07', actor_roles: ['care_agent'], event: 'unmask', outcome: 'allowed', object_type: 'sub_token', object_id: sub(1), detail: { reason: '本人確認の電話' }, trace_id: trace(6) },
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
    { component: 'detector', last_event_time: ago(0.4), last_arrived_at: ago(0.2), records: 51240, errors: 0, updated_at: ago(0.2), lag_seconds: 11.0, idle_seconds: 12, error_rate: 0 },
    { component: 'loader', last_event_time: ago(0.2), last_arrived_at: ago(0.1), records: 71864, errors: 12, updated_at: ago(0.1), lag_seconds: 4.2, idle_seconds: 6, error_rate: 0.00017 },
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
    revenue_at_risk: { undercharged: 506485.5, overcharged: 4566690.0, total: 5073175.5, incidents: 4 },
    leakage_recovered: { undercharge_stopped: 88210.0, incidents: 2, credits_refunded: 199.0, credited_subscribers: 1 },
    incidents_open: 4,
    incidents_by_status: { open: 3, confirmed: 1, mitigated: 1, closed: 1 },
    time_to_detect_seconds: { incidents: 6, median: 142, p95: 268 },
  },
  adjustments: { by_status: { proposed: 3, reconciled: 1 } },
  security_24h: { 'access_denied:denied': 2, approval_granted: 1, 'leakage_blocked:denied': 1, unmask: 1 },
});

const citations = [
  { id: 'doc:T-007_v4:3.1', type: 'tariff_clause', label: 'データパック 2GB は ₹199。1 回の購入につき 1 回だけ引き落とす。', source_ref: 'T-007_v4.pdf p.2 §3.1', doc_id: 'T-007_v4:3.1' },
  { id: 'usage:FXREC-000184', type: 'usage', label: '利用記録 FXREC-000184', sub_token: sub(1) },
  { id: 'usage:FXREC-000185', type: 'usage', label: '利用記録 FXREC-000185', sub_token: sub(1) },
  { id: 'finding:FXFND-0031', type: 'finding', label: '検査結果 DUPLICATE_CHARGE', ref_id: 'FXREC-000185', sub_token: sub(1) },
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
  proposals: [],
  proposal_drafts: [],
});

let traceSeq = 100;
const json = (status: number, body: unknown): Response =>
  new Response(body === null ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', 'X-Trace-Id': trace(++traceSeq) } });
/** サーバーと同じエラーの形。 */
const fail = (status: number, code: string, message: string, fields?: { path: string; reason: string }[]): Response =>
  json(status, { error: { code, message, trace_id: trace(traceSeq + 1), ...(fields ? { fields } : {}) } });
const forbidden = () => fail(403, 'forbidden', 'この操作は許可されていない');
const notFound = () => fail(404, 'not_found', 'リクエストを処理できない');
const adjView = (a: Record<string, unknown>) => {
  const approvals = a.approvals as { role: string; decision: string }[];
  const have = approvals.filter((x) => x.decision === 'approved').map((x) => x.role);
  const { _items, ...rest } = a;
  return {
    ...rest,
    item_states: _items ?? a.item_states,
    missing_approvals: a.status === 'proposed' ? (a.required_approvals as string[]).filter((r) => !r.split('|').some((x) => have.includes(x))) : [],
  };
};
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

let firstIncidentCall: number | null = null;
let llmDown = false;

/** 画面の確認用。?fx=llm-down で縮退、?fx=fast で待ち時間なし。 */
function flags(): { fast: boolean } {
  const q = typeof location !== 'undefined' ? location.search : '';
  if (q.includes('fx=llm-down')) llmDown = true;
  return { fast: q.includes('fast') };
}

export const fixtureTransport: Transport = async (url, init) => {
  const { fast } = flags();
  const u = new URL(url);
  const path = u.pathname.replace(/^.*\/api\/v1/, '');
  const method = init.method ?? 'GET';
  const headers = (init.headers ?? {}) as Record<string, string>;
  const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
  await wait(fast ? 0 : 180);

  if (path === '/auth/login' && method === 'POST') {
    const user = FIXTURE_USERS.find((x) => x.user_id === body.user_id);
    if (!user) return fail(401, 'invalid_credentials', '利用者 ID かパスワードが違う');
    return json(200, { access_token: `fx.${user.user_id}`, token_type: 'Bearer', expires_at: ago(-480), user });
  }
  const auth = headers.Authorization ?? '';
  const me = FIXTURE_USERS.find((x) => auth === `Bearer fx.${x.user_id}`);
  if (!me) return fail(401, 'unauthenticated', 'ログインが要る');
  if (method !== 'GET' && !headers['Idempotency-Key']) return fail(400, 'idempotency_key_required', 'Idempotency-Key が要る');
  const is = (...roles: string[]) => roles.some((r) => me.roles.includes(r));
  let m: RegExpExecArray | null;

  if (path === '/auth/logout') return json(200, { ok: true });
  if (path === '/me') return json(200, me);

  if (path === '/incidents') {
    if (!is('ra_analyst', 'fraud_investigator', 'approver_ops', 'approver_finance')) return forbidden();
    // 最初の読み込みから 10 秒たつと、新しいインシデントが1件開く(行に光が通るのを確かめるため)。
    firstIncidentCall ??= Date.now();
    if (Date.now() - firstIncidentCall > 10_000 && !incidents.includes(lateIncident)) {
      const t = new Date().toISOString();
      Object.assign(lateIncident, { opened_at: t, first_alarm_at: t, updated_at: t });
      incidents.push(lateIncident);
    }
    return json(200, {
      items: incidents.map((i) => {
        const causes = i.causes as { cause: string; score: number }[];
        const im = i.impact as Record<string, unknown>;
        const { causes: _c, confirmed_by: _b, ...rest } = i;
        return {
          ...rest,
          merged_into: null,
          top_cause: causes[0] ? { cause: causes[0].cause, score: causes[0].score } : null,
          impact: { subscribers: im.subscribers, amount_over: im.amount_over, amount_under: im.amount_under, estimated: im.estimated },
        };
      }),
      total: incidents.length,
      limit: 200,
      offset: 0,
    });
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
  if ((m = /^\/incidents\/([^/]+)\/confirm$/.exec(path))) {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    const inc = incidents.find((i) => i.incident_id === decodeURIComponent(m![1]!));
    if (!inc) return notFound();
    inc.confirmed_cause = body.cause;
    inc.confirmed_by = me.user_id;
    inc.status = 'confirmed';
    return json(200, inc);
  }
  if (path === '/ranking') {
    if (!is('ra_analyst', 'fraud_investigator')) return forbidden();
    return json(200, ranking);
  }
  if (path === '/tariffs/changes') return json(200, { days: 7, as_of: ago(0), changes: tariffChanges });

  if ((m = /^\/subscribers\/([^/]+)\/(bill|explain|recharges)$/.exec(path))) {
    const token = decodeURIComponent(m[1]!);
    if (!/^\d{2}XX-CIRCLE\d{2}-SUB_[A-Z2-7]{12}$/.test(token)) return fail(422, 'validation_error', '入力の形か範囲が正しくない', [{ path: 'path.sub_token', reason: 'string_pattern_mismatch' }]);
    if (m[2] !== 'recharges' && is('partner_agent', 'retail_agent')) return forbidden();
    if (is('care_agent') && me.circle && !token.includes(me.circle)) return forbidden();
    if (m[2] === 'recharges') {
      const rows = rechargeRows.filter((r) => !me.channel || r.channel === me.channel);
      return json(200, { sub_token: token, period: period(), total_amount: rows.reduce((t, r) => t + r.amount, 0), truncated: false, recharges: rows, ...(me.channel ? { channel: me.channel } : { findings: [] }) });
    }
    if (!/SUB_FIXTURE/.test(token)) return fail(404, 'not_found', 'この加入者の記録が無い');
    if (m[2] === 'bill') return json(200, billFor(token));
    await wait(fast ? 0 : 1200);
    const bill = billFor(token);
    const extra = { bill: { period: bill.period, totals: bill.totals, usage_summary: bill.usage_summary, findings: bill.findings } };
    if (llmDown)
      return json(200, {
        ...turn('【縮退モード】言語モデルを使えないため、記録から要点だけを示します。\n・二重課金の検査結果が 1 件(差 +₹199.00)\n・同じ開始時刻・同じ量の利用記録が 2 件', citations.slice(1), ['get_subscriber_usage'], true),
        ...extra,
      });
    return json(200, {
      ...turn(
        '昨日、データパック 2GB(₹199)が 2 回引き落とされています。開始時刻と量が同じ利用記録が 2 件あり、record_id だけが違います [cite:usage:FXREC-000184] [cite:usage:FXREC-000185]。タリフ文書では、このパックは 1 回の購入につき 1 回だけ引き落とすと定めています [cite:doc:T-007_v4:3.1]。2 件目は二重課金の検査でも検出されています [cite:finding:FXFND-0031]。\n\n対応の案: 2 件目の ₹199.00 を単発の補償として提案する(承認が要ります)。',
        citations,
        ['get_subscriber_usage', 'get_recharge_history', 'lookup_tariff'],
      ),
      ...extra,
    });
  }
  if (path === '/unmask') {
    if (!me.entitlements.includes('unmask')) return forbidden();
    if (String(body.reason ?? '').trim().length < 10) return fail(422, 'validation_error', '入力の形か範囲が正しくない', [{ path: 'body.reason', reason: 'string_too_short' }]);
    return json(200, { token: body.token, kind: 'msisdn', value: '合成値-98XXXXXX01(フィクスチャ)' });
  }

  if (path === '/adjustments' && method === 'GET') {
    if (!is('ra_analyst', 'care_agent', 'fraud_investigator', 'approver_ops', 'approver_finance')) return forbidden();
    return json(200, { items: adjustments.filter((a) => !is('care_agent') || a.requested_by === me.user_id).map(adjView), limit: 200, offset: 0 });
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
  if ((m = /^\/adjustments\/([^/]+)\/(approve|reject|reverse)$/.exec(path))) {
    const a = adjustments.find((x) => x.adjustment_id === m![1]);
    if (!a) return notFound();
    if (!is('approver_ops', 'approver_finance') || a.requested_by === me.user_id) return forbidden();
    const approvals = a.approvals as Record<string, unknown>[];
    if (m[2] === 'reverse') {
      a.status = 'reversed';
      a.reversal_requested = true;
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
    if (typeof body.message !== 'string' || !body.message) return fail(422, 'validation_error', '入力の形か範囲が正しくない', [{ path: 'body.message', reason: 'missing' }]);
    await wait(fast ? 0 : 2600);
    if (llmDown)
      return json(
        200,
        turn(
          '【縮退モード】言語モデルを使えないため、記録から要点だけを示します。検査・アラーム・インシデントの集計は動いています。アラーム 164 件、影響 82,140 加入者、取りすぎ ₹4,107,000.00。',
          [{ id: 'incident:INC-FX-0001', type: 'incident', label: 'T-014 のデータ課金が料金表より高い' }],
          ['get_incident_status'],
          true,
        ),
      );
    return json(
      200,
      turn(
        '最も有力な原因は料金設定です(スコア 0.86)。T-014 の設定 v37 が最初のアラームの 6 分前に配布され [cite:tariff-change:41]、その後の料金の不一致はすべて T-014 の default 区分に集まっています。文書の単価は ₹0.10/MB ですが、課金は ₹0.25/MB で行われています [cite:doc:T-014_v3:3.1]。影響は 82,140 加入者、取りすぎは ₹4,107,000.00 です。',
        [
          { id: 'doc:T-014_v3:3.1', type: 'tariff_clause', label: 'データの単価は ₹0.10/MB。', source_ref: 'T-014_v3.pdf p.2 §3.1', doc_id: 'T-014_v3:3.1' },
          { id: 'incident:INC-FX-0001', type: 'incident', label: 'T-014 のデータ課金が料金表より高い' },
          { id: 'tariff-change:41', type: 'tariff_change', label: 'T-014 config_release v37', source_ref: 'NE_FIXTUREACHGB' },
        ],
        ['get_incident_status', 'lookup_tariff', 'get_tariff_changes'],
      ),
    );
  }

  if (path === '/search') {
    if (!is('ra_analyst', 'fraud_investigator', 'care_agent')) return forbidden();
    const all = [
      { doc_id: 'T-014_v3:3.1', kind: 'tariff_clause', title: 'T-014 Data Saver 2GB — 3.1 データの単価', snippet: 'データの単価は ₹0.10/MB。zero-rated の区分は無い。', plan: 'T-014', circle: null, doc_date: '2026-12-08', source_ref: 'T-014_v3.pdf p.2 §3.1', score: 0.91 },
      { doc_id: 'incident:INC-FX-0003', kind: 'incident', title: 'パック ₹199 の二重引き落とし', snippet: '同じ加入者・開始時刻・量で record_id だけが違う記録。原因は中継。', plan: 'T-007', circle: 'CIRCLE07', doc_date: '2026-12-13', source_ref: 'INC-FX-0003', score: 0.74 },
      { doc_id: 'complaint:FXCMP-0412', kind: 'complaint', title: 'データ料金が高い', snippet: '今朝からデータの残高の減りが早い。98XX-CIRCLE07-SUB_FIXTUREAAAAB', plan: 'T-014', circle: 'CIRCLE07', doc_date: '2026-12-14', source_ref: 'FXCMP-0412', score: 0.62 },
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
