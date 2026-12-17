//! 送り手の本体。利用を作り、課金し、残高を動かし、装置のファイルに入れて置き、チャージとログを流し、障害を当てる。
//!
//! 受け持ち: 写しの番号 k が `k % shards == shard` の加入者と、写し r が `r % shards == shard` の装置。
//! 過去づくりは shards 個を並べて走らせ、生きた送り手は 1 つ(shards = 1)で全部を受け持つ。

use crate::out::{Inbox, Messages};
use crate::world::*;
use rand::rngs::SmallRng;
use rand::{Rng, SeedableRng};
use rand_distr::{Distribution, LogNormal};
use serde_json::{json, Map, Value};
use std::cmp::Reverse;
use std::collections::{BTreeMap, BinaryHeap, HashMap, HashSet, VecDeque};
use std::io::Write;
use std::rc::Rc;
use std::sync::Arc;

/// 同じ人の記録は、課金の順番が決まるよう、少なくとも1秒ずらす
pub const MIN_GAP: i64 = 1;
/// 残高が足りないとき、使う前にチャージする割合。残りは、残高の分だけ使えて(足りなければ使えずに)、しばらく使わない
const TOPUP_FIRST_P: f64 = 0.5;
/// たくさん使う人(型ごとに決まる)の割合と、1回の量の倍率
const HEAVY_P: f64 = 0.03;
const HEAVY_FACTOR: f64 = 25.0;
/// SMS は続けて送られる: 1通のあとに、もう1通が続く確からしさ(最大 5 通まで)
const SMS_BURST_P: f64 = 0.45;
/// ふだんのファイルの遅れ: この割合のファイルは、転送が詰まって数分〜2時間遅れる
const LATE_FILE_P: f64 = 0.03;
/// 同じファイルがもう一度届く(転送のやり直し)割合
const RESEND_P: f64 = 0.002;
/// 壊れた行(途中で切れる、欄が空、形が違う)の割合
const BAD_LINE_P: f64 = 0.0002;
pub const SETTLEMENT_DELAY_S: i64 = DAY + 2 * 3600;
pub const PARTNER_SYNC_S: i64 = 6 * 3600;
pub const PARTNER_SYNC_FAILED_S: i64 = 2 * 3600;
pub const UNKNOWN_RATING: &str = "OCS-CONF";
const DENOMS: [i64; 12] = [1900, 2900, 4900, 7900, 9900, 14900, 19900, 23900, 29900, 39900, 49900, 59900]; // チャージの額面(パイサ)

pub const NONE: i64 = i64::MIN;
const ST_OK: u8 = 0;
const ST_DROPPED: u8 = 1;
const ST_MISSING: u8 = 2;

#[derive(Clone)]
pub struct Rec {
    pub idx: u32,
    pub svc: u8,
    pub rg: u8,
    pub tariff: u16,
    pub partner: u8, // 255 = なし
    pub state: u8,
    pub gt: u16, // ラベルの番号(0 = なし)
    pub cell: u32,
    pub start: i64,
    pub qty: i64,
    pub rated: i64, // NONE = 未課金
    pub expected: i64,
    pub rid: u64,
}

pub struct LiveFile {
    pub ne: usize,
    pub slot: i64,
    pub recs: Vec<Rec>,
    pub created: i64,
    pub seq: i64,
    pub name: String,
    pub day: String,
    pub declared: usize,
    pub records_in: usize,
    pub lost: bool,
    pub copy: bool,
    pub labels: Vec<u16>,
    pub stage: u8, // 0 both, 1 mediation, 2 transit
    pub due: i64,
}

impl LiveFile {
    fn new(ne: usize, slot: i64) -> LiveFile {
        LiveFile { ne, slot, recs: Vec::new(), created: 0, seq: 0, name: String::new(), day: String::new(),
                   declared: 0, records_in: 0, lost: false, copy: false, labels: Vec::new(), stage: 0, due: 0 }
    }
    fn present(&self) -> impl Iterator<Item = &Rec> {
        self.recs.iter().filter(|r| r.state == ST_OK)
    }
    fn present_count(&self) -> usize {
        self.recs.iter().filter(|r| r.state == ST_OK).count()
    }
}

#[derive(Clone)]
pub struct Inj {
    pub id: String,
    pub kind: String,
    pub params: Map<String, Value>,
    pub started_at: i64,
    pub until: Option<i64>,
    pub targets: Map<String, Value>,
    pub counts: BTreeMap<String, i64>,
    pub status: String,
    pub error: String,
    pub label: u16,
}

impl Inj {
    pub fn add(&mut self, k: &str, n: i64) {
        *self.counts.entry(k.to_string()).or_insert(0) += n;
    }
    pub fn view(&self) -> Value {
        json!({"id": self.id, "kind": self.kind, "status": self.status, "params": self.params, "targets": self.targets,
               "started_at": if self.started_at > 0 { Value::String(ts(self.started_at)) } else { Value::Null },
               "until": self.until.map(ts), "counts": self.counts, "error": self.error})
    }
    fn pf(&self, k: &str) -> f64 {
        self.params.get(k).and_then(|v| v.as_f64().or_else(|| v.as_str().and_then(|s| s.parse().ok()))).unwrap_or(0.0)
    }
    fn pb(&self, k: &str) -> bool {
        self.params.get(k).and_then(|v| v.as_bool()).unwrap_or(false)
    }
    fn ts_list(&self, k: &str) -> Vec<String> {
        self.targets.get(k).and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default()
    }
    fn ts_str(&self, k: &str) -> String {
        self.targets.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string()
    }
}

type Msg = (i64, u64, &'static str, String, u64, String);

/// 正解のための控え(過去づくりのときだけ)。1行1件の JSON。
pub struct Facts {
    w: std::io::BufWriter<std::fs::File>,
    watch: HashSet<usize>,
    dup_seen: HashSet<u32>,
    special: Option<(u32, i64, i64)>, // 0.199 の記録 (idx, start, qty)
}

impl Facts {
    pub fn new(path: &std::path::Path, watch: &[usize]) -> Facts {
        Facts { w: std::io::BufWriter::with_capacity(1 << 20, std::fs::File::create(path).unwrap()),
                watch: watch.iter().copied().collect(), dup_seen: HashSet::new(), special: None }
    }
    fn put(&mut self, v: Value) {
        serde_json::to_writer(&mut self.w, &v).unwrap();
        self.w.write_all(b"\n").unwrap();
    }
    pub fn close(&mut self) {
        self.w.flush().unwrap();
    }
}

pub struct Engine {
    pub w: Arc<WorldIn>,
    pub pop: Arc<Population>,
    pub shard: usize,
    pub shards: usize,
    pub leader: bool,
    pub rng: SmallRng,
    pub mixer: Mixer,
    pub els: Vec<Ne>,
    pub(crate) by_label: HashMap<String, usize>,
    gw: HashMap<String, Vec<usize>>,
    msc: HashMap<String, Vec<usize>>,
    smsc: Vec<usize>,
    pub(crate) roam: Vec<usize>,
    pub(crate) cfg_ne: usize,
    charging: Vec<usize>,
    noise_all: Vec<usize>,
    noise_med: Vec<usize>,
    hosts: Vec<String>,
    // 世界の表
    pub tariff_ids: Vec<String>,
    pub(crate) tariff_ix: HashMap<String, u16>,
    pub(crate) doc_rates: Vec<Rates>,
    pub rates: Vec<Rates>,
    pub active_version: Vec<i64>,
    pub cells: Vec<String>,
    cell_ix: HashMap<String, u32>,
    sub_cells: Vec<[u32; 3]>,
    /// セル → その写し(先頭は自分)。本番の人数のとき、人数に合わせてセルを増やす
    cell_var: Vec<Vec<u32>>,
    /// 装置ごとの時計のずれ(秒)。記録の時刻、ファイルの作成時刻、ログの時刻に乗る
    pub(crate) skew: Vec<i64>,
    pub(crate) sub_tariff: Vec<u16>,
    partner_cells: Vec<Vec<u32>>,
    partner_cum: Vec<f64>,
    pub book: Book,
    pub log_from: Option<i64>,
    pub labels: Vec<String>,
    label_ix: HashMap<String, u16>,
    pub tariff_label: BTreeMap<u16, u16>,
    habit_idx: Vec<u32>,
    habit_cum: Vec<f64>,
    habit_rate: f64,
    pub peak_rate: f64,
    pub file_records: usize,
    pub release_lag: i64,
    pub log_ratio: f64,
    schedule: Vec<Value>,
    plan_199: Option<(String, i64, i64)>,
    retention: HashMap<String, i64>,
    planned_dups: HashMap<String, (i64, i64)>,
    // 予定の読み直し(windows つき)が装置ごとに起きる時刻。過去を作るときは、その時間帯のファイルだけをそれまで残す
    planned_reread_at: HashMap<String, i64>,
    /// 直近のファイルを残すか(人が後から読み直しを注入できる live だけ true)。
    pub keep_recent: bool,
    // 状態
    pub seq: BTreeMap<String, i64>,
    pub counter: BTreeMap<String, u64>,
    pub last_created: BTreeMap<String, i64>,
    pub recharge_no: u64,
    pub id_tag: String,
    pub log_no: u64,
    pub bal: Vec<i64>,
    pub last: Vec<i64>,
    pub settle: BTreeMap<(String, i64), BTreeMap<u8, (i64, i64, Vec<String>)>>,
    pub ours: BTreeMap<(String, i64), BTreeMap<u8, (i64, i64)>>,
    pub next_sync: BTreeMap<String, i64>,
    pub injections: Vec<Inj>,
    pub inj_ix: HashMap<String, usize>,
    pub active: BTreeMap<String, Vec<usize>>,
    pub carry: BTreeMap<String, f64>,
    pub(crate) fraud_carry: BTreeMap<String, f64>,
    pub gen_until: Option<f64>,
    pub now: i64,
    // 動いている間だけのもの
    pub(crate) open: BTreeMap<usize, LiveFile>,
    pub(crate) outq: BTreeMap<usize, VecDeque<Rc<LiveFile>>>,
    pub(crate) history: BTreeMap<usize, VecDeque<Rc<LiveFile>>>,
    copies: BinaryHeap<Reverse<(i64, u64, usize, usize)>>, // (時刻, 番号, 装置, 障害)… 元は copy_src に
    copy_src: HashMap<u64, Rc<LiveFile>>,
    copy_no: u64,
    pub(crate) unstalled: BTreeMap<usize, i64>,
    gap_after: BTreeMap<usize, Vec<u16>>,
    timed: BinaryHeap<Reverse<MsgOrd>>,
    timed_no: u64,
    pub stats: BTreeMap<&'static str, u64>,
    pub records: u64,
    pub skipped: u64,
    pub facts: Option<Facts>,
    pub ocs: Option<String>,
    pending_labels: Vec<(i64, String, Value)>,
    resend: Vec<(i64, Rc<LiveFile>)>,
    /// 1日の波を使わず、いつも peak_rate で作る(負荷試験で、山の速さを何時間も保つとき)
    pub flat: bool,
    // SMS の続き(時刻が来たら作る)。起こし直すと消える(数秒〜数分ぶんの SMS だけ)
    bursts: BTreeMap<(i64, u64), (Rec, usize, u8)>,
    burst_seq: u64,
    // 苦情(流し続けの送り手だけ。complaints.rs)
    pub complaints_on: bool,
    pub(crate) cq: BTreeMap<(i64, u64), crate::complaints::Pending>,
    pub(crate) complaint_seq: u64,
    pub(crate) noticed: BTreeMap<(String, u32), crate::complaints::Noted>,
    pub(crate) complaint_no: u64,
    pub(crate) city: HashMap<String, String>,
}

pub struct MsgOrd(pub Msg);
impl PartialEq for MsgOrd {
    fn eq(&self, o: &Self) -> bool {
        (self.0 .0, self.0 .1) == (o.0 .0, o.0 .1)
    }
}
impl Eq for MsgOrd {}
impl PartialOrd for MsgOrd {
    fn partial_cmp(&self, o: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(o))
    }
}
impl Ord for MsgOrd {
    fn cmp(&self, o: &Self) -> std::cmp::Ordering {
        (self.0 .0, self.0 .1).cmp(&(o.0 .0, o.0 .1))
    }
}

pub fn local_size(pop: &Population, shards: usize) -> usize {
    (pop.max_copies() + shards - 1) / shards * pop.b
}

impl Engine {
    pub fn new(w: Arc<WorldIn>, pop: Arc<Population>, shard: usize, shards: usize, seed: u64) -> Engine {
        assert!(pop.r % shards == 0, "受け持ちの数 {shards} は装置の写しの数 {} を割り切ること", pop.r);
        let els = element_replicas(&w, pop.r);
        let by_label: HashMap<String, usize> = els.iter().enumerate().map(|(i, e)| (e.label.clone(), i)).collect();
        let inst = |base: &str| -> Vec<usize> {
            (0..pop.r).map(|k| by_label[&if k == 0 { base.to_string() } else { format!("{base}-r{k}") }]).collect()
        };
        let mut gw = HashMap::new();
        let mut msc = HashMap::new();
        let mut smsc = vec![];
        let mut roam = vec![];
        let mut cfg_ne = 0;
        let mut charging = vec![];
        for (i, e) in els.iter().enumerate() {
            if e.replica != 0 {
                continue;
            }
            match e.kind.as_str() {
                "data-gateway" => e.circles.iter().for_each(|c| { gw.insert(c.clone(), inst(&e.label)); }),
                "voice-mediation" => e.circles.iter().for_each(|c| { msc.insert(c.clone(), inst(&e.label)); }),
                "sms-mediation" => smsc = inst(&e.label),
                "roaming-mediation" => roam = inst(&e.label),
                "config-release" => cfg_ne = i,
                "charging" => charging.push(i),
                _ => {}
            }
        }
        let noise_all: Vec<usize> = els.iter().enumerate().filter(|(_, e)| e.replica == 0).map(|(i, _)| i).collect();
        let noise_med: Vec<usize> = noise_all.iter().copied().filter(|i| els[*i].fmt != Fmt::None).collect();
        let mut hosts: Vec<String> = noise_all.iter().map(|i| els[*i].host.clone()).collect();
        hosts.extend(w.extra_hosts.iter().cloned());

        let tariff_ids: Vec<String> = w.tariffs.iter().map(|t| t.tariff_id.clone()).collect();
        let tariff_ix: HashMap<String, u16> = tariff_ids.iter().enumerate().map(|(i, t)| (t.clone(), i as u16)).collect();
        let doc_rates: Vec<Rates> = w.tariffs.iter().map(|t| rates_from(&t.rates, &t.zero_rated)).collect();
        let mut cells: Vec<String> = vec![];
        let mut cell_ix: HashMap<String, u32> = HashMap::new();
        let mut intern = |c: &String, cells: &mut Vec<String>| -> u32 {
            if let Some(i) = cell_ix.get(c) {
                return *i;
            }
            cells.push(c.clone());
            cell_ix.insert(c.clone(), (cells.len() - 1) as u32);
            (cells.len() - 1) as u32
        };
        let sub_cells: Vec<[u32; 3]> = w.types.iter().map(|s| [intern(&s.cells[0], &mut cells), intern(&s.cells[1], &mut cells), intern(&s.cells[2], &mut cells)]).collect();
        let partner_cells: Vec<Vec<u32>> = w.partners.iter().map(|p| p.cells.iter().map(|c| intern(c, &mut cells)).collect()).collect();
        let mut cl_keys: Vec<&String> = w.cluster_cells.keys().collect();
        cl_keys.sort();
        for k in cl_keys {
            for c in &w.cluster_cells[k] {
                intern(c, &mut cells);
            }
        }
        // 国内のセルだけ、人数に合わせて写しを作る(名前は元の名前 + 2桁。参照表 cells.csv も同じ決まりで書く)
        let domestic: HashSet<&String> = w.cells.iter().collect();
        let m = w.cell_variants.clamp(1, 100);
        let base = cells.len();
        let mut cell_var: Vec<Vec<u32>> = (0..base).map(|i| vec![i as u32]).collect();
        if m > 1 {
            for i in 0..base {
                if domestic.contains(&cells[i]) {
                    for j in 1..m {
                        cells.push(format!("{}{j:02}", cells[i]));
                        cell_var[i].push((cells.len() - 1) as u32);
                    }
                }
            }
        }
        let cell_ix: HashMap<String, u32> = cells.iter().enumerate().map(|(i, c)| (c.clone(), i as u32)).collect();
        let skew: Vec<i64> = els.iter().map(clock_skew).collect();
        let sub_tariff: Vec<u16> = w.types.iter().map(|s| tariff_ix[&s.tariff_id]).collect();
        let mut acc = 0.0;
        let partner_cum: Vec<f64> = w.partners.iter().map(|p| { acc += p.weight; acc }).collect();
        let mixer = Mixer::new(&w, &pop, shard, shards);
        let mut habit_idx = vec![];
        let mut habit_cum = vec![];
        let mut acc = 0.0;
        for s in &w.types {
            let n = pop.owned(s.idx, shard, shards);
            if s.status != "suspended" && n > 0 {
                acc += (0.3 + s.activity) * n as f64;
                habit_idx.push(s.idx as u32);
                habit_cum.push(acc);
            }
        }
        let active = w.types.iter().filter(|s| s.status != "suspended").count() as f64 / pop.b as f64;
        let habit_rate = 0.05 * active * pop.n as f64 / shards as f64 / 86400.0;
        let mut schedule = w.plan.schedule.clone();
        schedule.sort_by_key(|i| i["start"].as_i64().unwrap_or(0));
        let mut planned_dups = HashMap::new();
        let mut planned_reread_at = HashMap::new();
        for i in &schedule {
            if i["kind"] == "duplicate" && i["params"]["once"].as_bool().unwrap_or(false) {
                if let Some(ws) = i["params"]["windows"].as_object() {
                    for (lab, v) in ws {
                        planned_dups.insert(lab.clone(), (v[0].as_i64().unwrap(), v[1].as_i64().unwrap()));
                        planned_reread_at.insert(lab.clone(), i["start"].as_i64().unwrap_or(i64::MAX));
                    }
                }
            }
        }
        let plan_199 = w.plan.plan_199.as_ref().map(|p| (p["element"].as_str().unwrap().to_string(), p["from"].as_i64().unwrap(), p["to"].as_i64().unwrap()));
        let size = local_size(&pop, shards);
        let book = Book::new(&w.releases);
        let ntar = tariff_ids.len();
        let mut e = Engine {
            w: w.clone(), pop: pop.clone(), shard, shards, leader: shard == 0,
            rng: SmallRng::seed_from_u64(seed ^ (shard as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15)),
            mixer, els, by_label, gw, msc, smsc, roam, cfg_ne, charging, noise_all, noise_med, hosts,
            tariff_ids, tariff_ix, rates: doc_rates.clone(), doc_rates, active_version: vec![0; ntar],
            cells, cell_ix, sub_cells, cell_var, skew, sub_tariff, partner_cells, partner_cum, book, log_from: None,
            labels: vec![String::new()], label_ix: HashMap::new(), tariff_label: BTreeMap::new(),
            habit_idx, habit_cum, habit_rate, peak_rate: w.peak_rate / shards as f64, file_records: w.file_records.max(1),
            release_lag: 0, log_ratio: 0.03, schedule, plan_199, retention: w.plan.retention.clone(), planned_dups,
            planned_reread_at, keep_recent: false,
            seq: BTreeMap::new(), counter: BTreeMap::new(), last_created: BTreeMap::new(), recharge_no: 0, id_tag: String::new(),
            log_no: 0, bal: vec![0; size], last: vec![0; size], settle: BTreeMap::new(), ours: BTreeMap::new(),
            next_sync: BTreeMap::new(), injections: vec![], inj_ix: HashMap::new(), active: BTreeMap::new(),
            carry: BTreeMap::new(), fraud_carry: BTreeMap::new(), gen_until: None, now: 0,
            open: BTreeMap::new(), outq: BTreeMap::new(), history: BTreeMap::new(), copies: BinaryHeap::new(),
            copy_src: HashMap::new(), copy_no: 0, unstalled: BTreeMap::new(), gap_after: BTreeMap::new(),
            timed: BinaryHeap::new(), timed_no: 0, stats: BTreeMap::new(), records: 0, skipped: 0, facts: None, ocs: None,
            pending_labels: vec![], resend: vec![], flat: false, bursts: BTreeMap::new(), burst_seq: 0,
            complaints_on: false, cq: BTreeMap::new(), complaint_seq: 0, noticed: BTreeMap::new(), complaint_no: 0,
            city: w.circles.iter().map(|c| (c.code.clone(), c.city.clone())).collect(),
        };
        for (tid, lab) in &w.plan.tariff_label {
            let l = e.label_of(lab);
            e.tariff_label.insert(e.tariff_ix[tid], l);
        }
        for li in 0..size {
            let idx = e.idx_of(li);
            if idx < e.pop.n {
                e.bal[li] = if idx < e.pop.b { w.opening[idx] } else { e.pop.opening(idx) };
            }
        }
        e
    }

    /// 過去を作らずに始める(流し続けの送り手を、世界だけから起こすとき)。過去の障害の段取りは、過去のためのものなので使わない。
    pub fn start_fresh(&mut self) {
        self.schedule.clear();
        self.planned_dups.clear();
        self.plan_199 = None;
    }

    /// いまの量の、山に対する割合(平らにしているときは 1)
    pub fn level(&self, t: i64) -> f64 {
        if self.flat { 1.0 } else { self.mixer.level(t) }
    }

    pub fn label_of(&mut self, s: &str) -> u16 {
        if s.is_empty() {
            return 0;
        }
        if let Some(i) = self.label_ix.get(s) {
            return *i;
        }
        self.labels.push(s.to_string());
        let i = (self.labels.len() - 1) as u16;
        self.label_ix.insert(s.to_string(), i);
        i
    }

    // ---- 受け持つ加入者の添字

    pub fn idx_of(&self, li: usize) -> usize {
        let b = self.pop.b;
        ((li / b) * self.shards + self.shard) * b + li % b
    }
    #[inline]
    pub fn li(&self, idx: usize) -> usize {
        let b = self.pop.b;
        (idx / b / self.shards) * b + idx % b
    }
    fn copy_of(&mut self, b: usize) -> usize {
        let n = self.pop.owned(b, self.shard, self.shards);
        let k = self.shard + self.shards * if n > 1 { self.rng.gen_range(0..n) } else { 0 };
        b + self.pop.b * k
    }
    pub fn owns(&self, ne: usize) -> bool {
        let e = &self.els[ne];
        if e.fmt == Fmt::None {
            return self.leader;
        }
        e.replica % self.shards == self.shard
    }

    // ---- 送る

    fn later(&mut self, when: i64, topic: &'static str, key: String, line_no: u64, value: String) {
        self.timed_no += 1;
        self.timed.push(Reverse(MsgOrd((when, self.timed_no, topic, key, line_no, value))));
    }

    pub(crate) fn log(&mut self, when: i64, ne: usize, level: &str, comp: &str, event: &str, attrs: &[(&str, String)], msg: &str) {
        self.log_no += 1;
        let e = &self.els[ne];
        let kv: String = attrs.iter().map(|(k, v)| format!(" {k}={v}")).collect();
        let line = format!("{} host={} ip={} level={level} comp={comp} event={event}{kv} msg=\"{msg}\"", ts(when + self.skew[ne]), e.host, e.ip);
        let host = e.host.clone();
        let no = self.log_no;
        self.later(when, "op.log", host, no, line);
    }

    pub(crate) fn label_msg(&mut self, msgs: &mut dyn Messages, when: i64, key: &str, v: Value) {
        if self.facts.is_some() {
            return; // 過去づくりでは書かない(正解のファイルにまとめる)
        }
        msgs.send(when, "eval.label", key, 1, &v.to_string());
        *self.stats.entry("eval.label").or_insert(0) += 1;
    }

    // ---------------------------------------------------------------- 1回の見回り

    /// いまの時刻まで作って送る。決まった出来事(版の切り替え、段取りした障害の始めと終わり)の時刻で区切って作る。
    pub fn step(&mut self, now: f64, inbox: &mut dyn Inbox, msgs: &mut dyn Messages) {
        let t = now as i64;
        self.now = t;
        if self.gen_until.is_none() {
            self.gen_until = Some(now);
        }
        if self.log_from.is_none() {
            let g = self.gen_until.unwrap() as i64;
            self.log_from = Some(g);
            self.events_until(g, msgs);
        }
        while now > self.gen_until.unwrap() {
            let g = self.gen_until.unwrap();
            let edge = self.next_edge(g, now);
            self.generate(g, edge);
            self.gen_until = Some(edge);
            self.events_until(edge as i64, msgs);
        }
        self.close_due(t);
        self.make_copies(t, msgs);
        self.partner_sync(t);
        self.flush(t, false, inbox, msgs);
    }

    fn next_edge(&self, t0: f64, t1: f64) -> f64 {
        let mut edge = t1;
        if self.ocs.is_none() {
            if let Some(n) = self.book.next_after(t0 as i64) {
                if t0 < n as f64 && (n as f64) < edge {
                    edge = n as f64;
                }
            }
        }
        for item in &self.schedule {
            for k in ["start", "until"] {
                let at = item[k].as_i64().unwrap_or(i64::MAX) as f64;
                if t0 < at && at < edge {
                    edge = at;
                }
            }
        }
        for v in self.active.values() {
            for i in v {
                if let Some(u) = self.injections[*i].until {
                    let u = u as f64;
                    if t0 < u && u < edge {
                        edge = u;
                    }
                }
            }
        }
        edge
    }

    pub fn events_until(&mut self, t: i64, msgs: &mut dyn Messages) {
        if self.ocs.is_none() {
            while self.book.pos < self.book.events.len() && self.book.events[self.book.pos].0 <= t {
                let (at, tid, ver) = self.book.events[self.book.pos].clone();
                self.book.pos += 1;
                let ti = self.tariff_ix[&tid] as usize;
                self.rates[ti] = ver.rates.clone();
                self.active_version[ti] = ver.config_version;
                if self.leader && self.log_from.map(|f| at >= f).unwrap_or(false) {
                    let cfg = self.cfg_ne;
                    self.log(at, cfg, "INFO", "charging", "TARIFF_RELEASE",
                             &[("tariff", tid.clone()), ("config_version", ver.config_version.to_string()), ("released_by", ver.released_by.clone())],
                             &format!("charging config release {} applied: {}", ver.change_ref, ver.note));
                }
            }
        }
        let due: Vec<Value> = self.schedule.iter().filter(|i| i["start"].as_i64().unwrap() <= t && !self.inj_ix.contains_key(i["id"].as_str().unwrap())).cloned().collect();
        for item in due {
            let at = item["start"].as_i64().unwrap();
            self.start(&item, at, msgs);
        }
        let mut ending: Vec<usize> = self.active.values().flatten().copied().filter(|i| self.injections[*i].until.map(|u| t >= u).unwrap_or(false)).collect();
        ending.sort_unstable();
        for i in ending {
            let u = self.injections[i].until.unwrap();
            self.stop(i, u, false, msgs);
        }
    }

    pub fn reindex(&mut self) {
        self.active.clear();
        for (i, inj) in self.injections.iter().enumerate() {
            if inj.status == "active" {
                self.active.entry(inj.kind.clone()).or_default().push(i);
            }
        }
    }

    pub(crate) fn active_of(&self, kind: &str) -> Vec<usize> {
        self.active.get(kind).cloned().unwrap_or_default()
    }

    // ---------------------------------------------------------------- 作る

    pub fn generate(&mut self, t0: f64, t1: f64) {
        let add = self.peak_rate * self.level(t0 as i64) * (t1 - t0);
        let c = self.carry.entry("usage".into()).or_insert(0.0);
        *c += add;
        let n = *c as usize;
        *c -= n as f64;
        let lo = t0 as i64;
        let hi = (t1 as i64 - 1).max(lo);
        let mut events: Vec<(i64, usize, u8, usize)> = Vec::with_capacity(n);
        for _ in 0..n {
            let start = self.rng.gen_range(lo..=hi);
            let (b, svc, ci) = self.mixer.pick(&mut self.rng, start);
            events.push((start, b, svc, ci));
        }
        events.sort_unstable();
        let vol: Vec<usize> = [self.active_of("surge"), self.active_of("decline")].concat();
        self.due_sms(t1);
        let mut lost = 0;
        for (start, mut b, svc, ci) in events {
            // 残高が無くて使えなかったら、その利用は起きない。量(毎秒の件数)はそろえるので、同じ種類の別の人に回し、
            // それでも回せなければ次の区切りに回す
            let mut done = false;
            for _ in 0..4 {
                match self.free(b, ci, start) {
                    Some(idx) if !self.usage_event(idx, svc, start, &vol, 0, ci) => b = self.mixer.pick_in(&mut self.rng, ci),
                    Some(_) => {
                        done = true;
                        break;
                    }
                    None => break,
                }
            }
            lost += !done as usize;
        }
        *self.carry.get_mut("usage").unwrap() += lost as f64;
        self.fraud(t0, t1);
        self.general_complaints(t0, t1);
        // 習慣のチャージ(加入者1人あたり1日 0.05 回)と、ふだんのログ(利用の件数に比例)
        let c = self.carry.entry("habit".into()).or_insert(0.0);
        *c += self.habit_rate * (t1 - t0);
        let k = *c as usize;
        *c -= k as f64;
        for _ in 0..k {
            let x = self.rng.gen::<f64>() * self.habit_cum.last().copied().unwrap_or(0.0);
            let b = self.habit_idx[bisect(&self.habit_cum, x).min(self.habit_idx.len() - 1)] as usize;
            let idx = self.copy_of(b);
            let when = self.rng.gen_range(lo..=hi);
            self.habit_recharge(idx, when);
        }
        let c = self.carry.entry("noise".into()).or_insert(0.0);
        *c += n as f64 * self.log_ratio;
        let k = *c as usize;
        *c -= k as f64;
        for _ in 0..k {
            let when = self.rng.gen_range(lo..=hi);
            self.log_no += 1;
            let (host, line) = self.noise_line(when);
            let no = self.log_no;
            self.later(when, "op.log", host, no, line);
        }
    }

    fn free(&mut self, mut b: usize, ci: usize, start: i64) -> Option<usize> {
        for _ in 0..8 {
            let idx = self.copy_of(b);
            if start >= self.last[self.li(idx)] + MIN_GAP {
                return Some(idx);
            }
            b = self.mixer.pick_in(&mut self.rng, ci);
        }
        self.skipped += 1;
        None
    }

    fn route(&self, idx: usize, svc: u8) -> usize {
        let r = idx / self.pop.b % self.pop.r;
        let c = &self.pop.ty(idx).circle;
        match svc {
            SVC_DATA => self.gw[c][r],
            SVC_VOICE => self.msc[c][r],
            SVC_SMS => self.smsc[r],
            _ => self.roam[r],
        }
    }

    fn vol_matches(&self, i: usize, ne: usize, svc: u8, idx: usize) -> bool {
        let inj = &self.injections[i];
        if let Some(s) = inj.params.get("service").and_then(|v| v.as_str()) {
            if !s.is_empty() && s != SVCS[svc as usize] {
                return false;
            }
        }
        if let Some(c) = inj.params.get("circle").and_then(|v| v.as_str()) {
            if !c.is_empty() && *c != self.pop.ty(idx).circle {
                return false;
            }
        }
        inj.ts_list("elements").iter().any(|l| *l == self.els[ne].label)
    }

    /// 使えなかった(残高が無かった)ときだけ false
    fn usage_event(&mut self, idx: usize, svc: u8, start: i64, vol: &[usize], label: u16, ci: usize) -> bool {
        // SMS は続けて送られる(下で続きを足す)。続きの分だけ、ひとまとまりの始まりを間引いて、量をそろえる
        let burst_mean = (1.0 - SMS_BURST_P.powi(5)) / (1.0 - SMS_BURST_P);
        if svc == SVC_SMS && label == 0 && self.rng.gen::<f64>() >= 1.0 / burst_mean {
            return true;
        }
        let ne = self.route(idx, svc);
        if !vol.is_empty() && label == 0 {
            let mut mult = 1.0;
            let mut hit = vec![];
            for &i in vol {
                if self.vol_matches(i, ne, svc, idx) {
                    let inj = &self.injections[i];
                    let f = if inj.kind == "surge" { inj.pf("factor") } else {
                        (1.0 - inj.pf("per_hour") * (start - inj.started_at) as f64 / 3600.0).max(0.0)
                    };
                    mult *= f;
                    hit.push(i);
                }
            }
            if !hit.is_empty() {
                if mult < 1.0 && self.rng.gen::<f64>() >= mult {
                    for i in hit {
                        self.injections[i].add("records_absent", 1);
                    }
                    return true;
                }
                let mut extra = mult - 1.0;
                let lab = self.injections[hit[0]].label;
                while extra > 0.0 && (extra >= 1.0 || self.rng.gen::<f64>() < extra) {
                    extra -= 1.0;
                    let b = self.mixer.pick_in(&mut self.rng, ci);
                    if let Some(other) = self.free(b, ci, start) {
                        self.usage_event(other, svc, start, vol, lab, ci);
                    }
                }
            }
        }
        let b = idx % self.pop.b;
        let (rg, cell, partner);
        if svc == SVC_ROAMING {
            let r = self.rng.gen::<f64>();
            rg = if r < 0.60 { RG_ROAM_DATA } else if r < 0.88 { RG_ROAM_VOICE } else { RG_ROAM_SMS };
            let x = self.rng.gen::<f64>() * self.partner_cum.last().unwrap();
            let p = bisect(&self.partner_cum, x).min(self.partner_cum.len() - 1);
            let cs = &self.partner_cells[p];
            cell = cs[self.rng.gen_range(0..cs.len())];
            partner = p as u8;
        } else {
            rg = match svc {
                SVC_VOICE => if self.rng.gen::<f64>() < 0.75 { RG_LOCAL } else { RG_STD },
                SVC_SMS => RG_SMS,
                _ => {
                    let r = self.rng.gen::<f64>();
                    if r < 0.70 { RG_DEFAULT } else if r < 0.92 { RG_ZR_SOCIAL } else { RG_ZR_EDU }
                }
            };
            let r = self.rng.gen::<f64>();
            let slot = if r < 0.70 { 0 } else if r < 0.85 { 1 } else { 2 };
            // 同じ人はいつも同じセルの写しを使う(写しの番号は人ごとに決まる)
            let vars = &self.cell_var[self.sub_cells[b][slot] as usize];
            cell = vars[(mix64(idx as u64 * 4 + slot as u64) % vars.len() as u64) as usize];
            partner = 255;
        }
        let heavy = unit(mix64(b as u64 ^ 0x4845_4156_5955_5345)) < HEAVY_P;
        let qty = draw_quantity(&mut self.rng, rg, heavy);
        let mut rec = Rec { idx: idx as u32, svc, rg, tariff: self.sub_tariff[b], partner, state: ST_OK, gt: 0, cell, start, qty,
                            rated: NONE, expected: 0, rid: 0 };
        if label != 0 {
            rec.gt = label;
            let i = self.inj_by_label(label);
            self.injections[i].add("records_labelled", 1);
        }
        let next = if svc == SVC_SMS && label == 0 { Some(rec.clone()) } else { None };
        if self.place(rec, ne, false).is_none() {
            return false;
        }
        if let Some(r) = next {
            self.next_sms(r, ne, 1);
        }
        true
    }

    /// SMS の続き(5〜90 秒あと)を決める。続きは、その時刻が来てから作る(先回りして作ると、まだ起きていない
    /// 記録が、それより前に閉じるファイルに入り、残高も前倒しで引かれる)
    fn next_sms(&mut self, mut r: Rec, ne: usize, n: u8) {
        if n >= 5 || self.rng.gen::<f64>() >= SMS_BURST_P {
            return;
        }
        r.start += self.rng.gen_range(5..=90);
        self.burst_seq += 1;
        self.bursts.insert((r.start, self.burst_seq), (r, ne, n));
    }

    /// 時刻の来た SMS の続きを作る(作る区間の終わり t1 より前のもの)
    fn due_sms(&mut self, t1: f64) {
        while let Some((&(start, no), _)) = self.bursts.iter().next() {
            if start as f64 >= t1 {
                break;
            }
            let (r, ne, n) = self.bursts.remove(&(start, no)).unwrap();
            let li = self.li(r.idx as usize);
            if self.last[li] > r.start {
                continue; // 残高が尽きて使えなくなった
            }
            let again = r.clone();
            if self.place(r, ne, false).is_some() {
                self.next_sms(again, ne, n + 1);
            }
        }
    }

    fn inj_by_label(&self, label: u16) -> usize {
        self.inj_ix[&self.labels[label as usize]]
    }

    /// 0円の不正: 選んだ回線が zr-social を1回あたり数 GB 流す。zero-rated でないタリフでも 0 円。
    fn fraud(&mut self, t0: f64, t1: f64) {
        for i in self.active_of("fraud") {
            let subs: Vec<usize> = self.injections[i].targets.get("subscriber_idx").and_then(|v| v.as_array())
                .map(|a| a.iter().filter_map(|x| x.as_u64()).map(|x| x as usize).collect()).unwrap_or_default();
            let per_hour = self.injections[i].pf("per_hour");
            let cluster = self.injections[i].ts_str("cluster");
            let id = self.injections[i].id.clone();
            let label = self.injections[i].label;
            for idx in subs {
                if idx >= self.pop.n || idx / self.pop.b % self.shards != self.shard {
                    continue; // ほかの受け持ちの回線
                }
                let key = format!("{id}/{idx}");
                if !self.fraud_carry.contains_key(&key) {
                    let r = self.rng.gen::<f64>();
                    self.fraud_carry.insert(key.clone(), r); // 回線ごとに積み始めをばらす
                }
                *self.fraud_carry.get_mut(&key).unwrap() += per_hour * (t1 - t0) / 3600.0;
                while self.fraud_carry[&key] >= 1.0 {
                    *self.fraud_carry.get_mut(&key).unwrap() -= 1.0;
                    let start = self.rng.gen_range(t0 as i64..=(t1 as i64 - 1).max(t0 as i64));
                    let ln = LogNormal::new(15.07, 0.4).unwrap();
                    let qty = (ln.sample(&mut self.rng) as i64).max(500_000);
                    let cs = &self.w.cluster_cells[&cluster];
                    let c = cs[self.rng.gen_range(0..cs.len())].clone();
                    let b = idx % self.pop.b;
                    let vars = &self.cell_var[self.cell_ix[&c] as usize];
                    let cell = vars[self.rng.gen_range(0..vars.len())];
                    let rec = Rec { idx: idx as u32, svc: SVC_DATA, rg: RG_ZR_SOCIAL, tariff: self.sub_tariff[b], partner: 255,
                                    state: ST_OK, gt: label, cell, start, qty, rated: NONE, expected: 0, rid: 0 };
                    let ne = self.route(idx, SVC_DATA);
                    let exp = self.place(rec, ne, true).unwrap_or(0);
                    self.injections[i].add("records_labelled", 1);
                    self.injections[i].add("amount_under_paise", exp);
                }
            }
        }
    }

    /// 課金し、残高を動かし、装置の開いたファイルに入れる。戻り値は文書どおりの額。
    fn place(&mut self, mut rec: Rec, ne: usize, zero: bool) -> Option<i64> {
        let idx = rec.idx as usize;
        let li = self.li(idx);
        let last = self.last[li];
        if rec.start < last + MIN_GAP && !zero {
            rec.start = last + MIN_GAP + self.rng.gen_range(0..20);
        }
        let mut pinj = None;
        if rec.partner != 255 {
            let pid = &self.w.partners[rec.partner as usize].partner_id;
            pinj = self.active_of("partner-gap").into_iter().find(|i| self.injections[*i].ts_str("partner_id") == *pid);
        }
        if self.plan_199.is_some() && rec.gt == 0 {
            self.maybe_199(&mut rec, ne);
        }
        let ti = rec.tariff as usize;
        rec.expected = self.doc_rates[ti].amount(rec.rg, rec.qty);
        if zero {
            rec.rated = 0;
        } else {
            rec.rated = self.rates[ti].amount(rec.rg, rec.qty);
            if rec.rated != rec.expected && rec.gt == 0 {
                rec.gt = match self.tariff_label.get(&rec.tariff) { Some(l) => *l, None => self.label_of(UNKNOWN_RATING) };
                let lab = self.labels[rec.gt as usize].clone();
                if let Some(&i) = self.inj_ix.get(&lab) {
                    self.injections[i].add("records_labelled", 1);
                    self.injections[i].add("amount_over_paise", rec.rated - rec.expected);
                }
            }
        }
        if let Some(pi) = pinj {
            if self.rng.gen::<f64>() < self.injections[pi].pf("missing") {
                rec.state = ST_MISSING;
                rec.rated = NONE;
                self.injections[pi].add("records_absent", 1);
                self.injections[pi].add("amount_under_paise", rec.expected);
                let l = self.injections[pi].label;
                self.settle_add(&rec, l);
                if self.facts.is_some() {
                    let v = json!({"f": "missing", "inj": self.injections[pi].id, "idx": rec.idx, "msisdn": self.pop.msisdn(idx),
                                   "circle": self.pop.ty(idx).circle, "start": rec.start, "expected": rec.expected});
                    self.facts.as_mut().unwrap().put(v);
                }
                self.last[li] = rec.start;
                return Some(rec.expected);
            }
            if self.injections[pi].pb("unrated") {
                rec.rated = NONE;
                rec.gt = self.injections[pi].label;
                self.injections[pi].add("records_labelled", 1);
                self.injections[pi].add("amount_under_paise", rec.expected);
                let lab = self.injections[pi].id.clone();
                self.unbilled(&lab, idx, rec.rg, rec.start);
            }
        }
        self.open_file(ne, rec.start);
        let lost = self.open[&ne].lost;
        if lost {
            rec.state = ST_DROPPED;
        } else if rec.gt == 0 {
            if let Some(i) = self.active_of("drop").into_iter().find(|i| self.injections[*i].ts_str("element") == self.els[ne].label) {
                if self.rng.gen::<f64>() < self.injections[i].pf("fraction") {
                    rec.state = ST_DROPPED;
                    let l = self.injections[i].label;
                    let stage = match self.injections[i].params.get("stage").and_then(|v| v.as_str()) { Some("mediation") => 1, Some("transit") => 2, _ => 0 };
                    let f = self.open.get_mut(&ne).unwrap();
                    if !f.labels.contains(&l) {
                        f.labels.push(l);
                    }
                    f.stage = stage;
                    self.injections[i].add("records_absent", 1);
                    self.injections[i].add("amount_under_paise", rec.expected);
                }
            }
        }
        if rec.state == ST_OK && rec.rated != NONE && rec.rated != 0 {
            let dbl = self.planned_dups.get(&self.els[ne].label).map(|w| w.0 <= rec.start && rec.start < w.1).unwrap_or(false);
            let amt = rec.rated * if dbl { 2 } else { 1 };
            if !self.charge(&mut rec, amt, dbl) {
                return None; // 残高が無く、使えなかった(記録は作られない)
            }
            if rec.gt != 0 && rec.rated > rec.expected && !lost {
                // 取りすぎた(料金の誤り、原因の分からない料金の差)。加入者が気づいて問い合わせるかもしれない
                let lab = self.labels[rec.gt as usize].clone();
                self.overcharged(&lab, "tariff", idx, rec.rg, rec.start, rec.rated - rec.expected);
            }
        } else {
            self.last[li] = last.max(rec.start);
        }
        let exp = rec.expected;
        let f = self.open.get_mut(&ne).unwrap();
        f.recs.push(rec);
        let full = f.recs.len() >= self.file_records;
        self.records += 1;
        if full {
            let when = self.now + self.rng.gen_range(2..=10);
            let f = self.open.remove(&ne).unwrap();
            self.close(f, when);
        }
        Some(exp)
    }

    /// 段取りどおり、ちょうど 199.00 になる量の記録を1件作る(読み直しで二重になる時間帯の、ゲートウェイの記録)。
    fn maybe_199(&mut self, rec: &mut Rec, ne: usize) {
        let (el, from, to) = self.plan_199.clone().unwrap();
        if self.els[ne].label != el || !(from + 1800 <= rec.start && rec.start < to) {
            return;
        }
        let r = &self.doc_rates[rec.tariff as usize];
        if r.is_zero(rec.rg) {
            return;
        }
        let (unit, price) = r.unit[rec.rg as usize];
        if 19900 % price != 0 || 19900 / price > 4096 {
            return;
        }
        rec.qty = (19900 / price - 1) * unit + self.rng.gen_range(1..=unit);
        self.plan_199 = None;
        if let Some(f) = self.facts.as_mut() {
            f.special = Some((rec.idx, rec.start, rec.qty));
        }
    }

    /// 残高から引く。足りなければ、半分はその前にチャージし、残りは残高の分だけ使えて(1単位も買えなければ使えない)、
    /// しばらく(中央値6時間、長いと何日も)使わない。使えなかったら false(記録は作らない)。
    fn charge(&mut self, rec: &mut Rec, amount: i64, dbl: bool) -> bool {
        let idx = rec.idx as usize;
        let li = self.li(idx);
        let bal = self.bal[li];
        let last = self.last[li];
        if bal < amount && rec.gt == 0 && !dbl && self.rng.gen::<f64>() >= TOPUP_FIRST_P {
            let ti = rec.tariff as usize;
            let (u, p) = self.rates[ti].unit[rec.rg as usize];
            let units = if bal > 0 && p > 0 && (rec.svc == SVC_DATA || rec.svc == SVC_VOICE) { bal / p } else { 0 };
            // 本番の人は1日に約20回使う。試験の小さい世界はそれより濃いので、休む時間を濃さで割り、休む時間の割合をそろえる
            let per_day = self.peak_rate * self.shards as f64 * 0.6 * 86400.0 / self.pop.n as f64;
            let dense = (per_day / 20.0).max(1.0);
            let away = ((LogNormal::new((6.0 * 3600.0f64).ln(), 1.2).unwrap().sample(&mut self.rng) / dense) as i64).clamp(60, 14 * DAY);
            self.last[li] = rec.start + away;
            if units == 0 {
                return false;
            }
            rec.qty = units * u; // 残高の分で打ち切られた
            rec.rated = self.rates[ti].amount(rec.rg, rec.qty);
            rec.expected = self.doc_rates[ti].amount(rec.rg, rec.qty);
            self.bal[li] -= rec.rated;
            return true;
        }
        if bal < amount {
            // 足りない分ちょうどではなく、その人のふだんの額面で入れる(足りなければ、足りる額面まで上げる)
            let need = amount - bal;
            let usual = self.usual_denom(idx);
            let top = DENOMS.iter().copied().find(|d| *d >= need.max(usual)).unwrap_or((need + 9999) / 10000 * 10000);
            if rec.start <= last + 1 {
                rec.start = last + 2;
            }
            let rt = self.rng.gen_range((last + 1).max(rec.start - 1800)..=rec.start - 1);
            let ch = self.channel(idx);
            self.recharge(idx, rt, top, &ch);
        }
        self.bal[li] -= amount;
        self.last[li] = rec.start;
        true
    }

    /// その人のふだんの額面(使う額が多い人ほど大きい。79〜299 ルピーが中心)
    fn usual_denom(&mut self, idx: usize) -> i64 {
        let centre = 3 + ((self.pop.ty(idx).monthly / 15.0) as i64).min(6);
        let k = (centre + self.rng.gen_range(-3..=2)).clamp(0, DENOMS.len() as i64 - 1);
        DENOMS[k as usize]
    }

    fn habit_recharge(&mut self, idx: usize, t: i64) {
        let li = self.li(idx);
        if self.last[li] > t {
            return; // 残高が尽きて、しばらく使っていない人
        }
        let t = t.max(self.last[li] + 1);
        let amount = self.usual_denom(idx);
        let ch = self.channel(idx);
        self.recharge(idx, t, amount, &ch);
        self.last[li] = t;
    }

    fn channel(&mut self, idx: usize) -> String {
        if self.rng.gen::<f64>() < 0.7 {
            return self.pop.ty(idx).preferred_channel.clone();
        }
        ["retail", "wallet", "partner"][self.rng.gen_range(0..3)].to_string()
    }

    fn recharge(&mut self, idx: usize, t: i64, amount: i64, channel: &str) {
        let li = self.li(idx);
        let before = self.bal[li];
        let after = before + amount;
        self.bal[li] = after;
        self.recharge_no += 1;
        let rid = format!("RCH{}{}{:07}", self.id_tag, &ymd(t)[2..], self.recharge_no);
        let m = self.pop.msisdn(idx);
        let value = format!("{{\"recharge_id\":\"{rid}\",\"msisdn\":\"{m}\",\"channel\":\"{channel}\",\"amount\":{},\"balance_before\":{},\"balance_after\":{},\"timestamp\":\"{}\"}}",
                            money(amount), money(before), money(after), ts(t));
        let no = self.recharge_no;
        if let Some(f) = self.facts.as_mut() {
            if idx < self.pop.b && f.watch.contains(&idx) {
                f.put(json!({"f": "recharge", "idx": idx, "time": t, "amount": amount, "channel": channel, "before": before, "after": after, "rid": rid}));
            }
        }
        self.later(t, "op.recharge", m, no, value);
    }

    // ---------------------------------------------------------------- ファイル

    fn open_file(&mut self, ne: usize, start: i64) {
        let rot = self.els[ne].rotation;
        let slot = start / rot * rot;
        if let Some(f) = self.open.get(&ne) {
            if f.slot < slot {
                let when = f.slot + rot + self.rng.gen_range(20..=90);
                let f = self.open.remove(&ne).unwrap();
                self.close(f, when);
            }
        }
        if !self.open.contains_key(&ne) {
            let mut f = LiveFile::new(ne, slot);
            for i in self.active_of("drop") {
                if self.injections[i].ts_str("element") == self.els[ne].label && self.rng.gen::<f64>() < self.injections[i].pf("lost_files") {
                    f.lost = true;
                    f.labels.push(self.injections[i].label);
                    self.injections[i].add("files_lost", 1);
                }
            }
            self.open.insert(ne, f);
        }
    }

    fn close_due(&mut self, t: i64) {
        let due: Vec<usize> = self.open.iter().filter(|(_, f)| f.slot + self.els[f.ne].rotation <= t).map(|(k, _)| *k).collect();
        for ne in due {
            let f = self.open.remove(&ne).unwrap();
            let when = f.slot + self.els[ne].rotation + self.rng.gen_range(20..=90);
            self.close(f, when);
        }
    }

    fn close(&mut self, mut f: LiveFile, created: i64) {
        let ne = f.ne;
        let label = self.els[ne].label.clone();
        // 作成時刻は、中のどの記録よりも後(まだ起きていない記録はファイルに入らない)
        let newest = f.recs.iter().map(|r| r.start).max().unwrap_or(0);
        let created = created.max(newest + 1).max(self.last_created.get(&label).copied().unwrap_or(0) + 1);
        self.last_created.insert(label.clone(), created);
        f.created = created;
        let s = self.seq.entry(label.clone()).or_insert(0);
        *s += 1;
        f.seq = *s;
        f.day = ymd(if f.copy { created } else { f.slot });
        let ext = if self.els[ne].fmt == Fmt::Csv { "csv" } else { "dat" };
        f.name = format!("USG_{label}_{}_{:06}.{ext}", f.day, f.seq);
        f.recs.sort_by_key(|r| (r.start, r.idx));
        let c = self.counter.entry(label.clone()).or_insert(0);
        for r in f.recs.iter_mut() {
            *c += 1;
            r.rid = *c;
        }
        let present = f.present_count();
        f.records_in = f.recs.len();
        f.declared = if f.stage == 1 { present } else { f.recs.len() };
        let when = created + self.rng.gen_range(1..=3);
        let mut labels = f.labels.clone();
        labels.sort_by(|a, b| self.labels[*a as usize].cmp(&self.labels[*b as usize]));
        if f.lost {
            self.log(when, ne, "ERROR", "mediation", "COLLECT_TIMEOUT", &[("seq", f.seq.to_string()), ("retries", "3".into())],
                     "collection from network element timed out, output file not written");
            for l in &labels {
                let i = self.inj_by_label(*l);
                self.injections[i].add("records_absent", f.recs.len() as i64);
                self.injections[i].add("amount_under_paise", f.recs.iter().map(|r| r.expected).sum());
                let g = self.gap_after.entry(ne).or_default();
                if !g.contains(l) {
                    g.push(*l);
                }
                self.eval_file(created, i, &f.name);
                if let Some(fa) = self.facts.as_mut() {
                    fa.put(json!({"f": "lost_file", "inj": self.labels[*l as usize], "file": f.name, "seq": f.seq, "records": f.recs.len()}));
                }
            }
        } else {
            let out = if f.stage == 2 { f.records_in } else { present };
            let mut msg = if f.copy { "file closed (reprocess batch)" } else { "file closed" };
            if out != f.records_in {
                msg = "file closed with record loss";
            }
            self.log(when, ne, if out == f.records_in { "INFO" } else { "WARN" }, "mediation", "FILE_CLOSE",
                     &[("file", f.name.clone()), ("seq", f.seq.to_string()), ("records_in", f.records_in.to_string()), ("records_out", out.to_string())], msg);
            let mut ev: Vec<u16> = self.gap_after.remove(&ne).unwrap_or_default();
            for l in &labels {
                if !ev.contains(l) {
                    ev.push(*l);
                }
            }
            ev.sort_by(|a, b| self.labels[*a as usize].cmp(&self.labels[*b as usize]));
            for l in ev {
                if let Some(&i) = self.inj_ix.get(&self.labels[l as usize]) {
                    self.eval_file(created, i, &f.name);
                }
            }
            for l in &labels {
                if let Some(&i) = self.inj_ix.get(&self.labels[*l as usize]) {
                    self.injections[i].add("files_affected", 1);
                }
                if present < f.records_in && !f.copy {
                    if let Some(fa) = self.facts.as_mut() {
                        fa.put(json!({"f": "short_file", "inj": self.labels[*l as usize], "file": f.name, "seq": f.seq, "declared": f.declared, "present": present}));
                    }
                }
            }
        }
        let charging_ne = self.charging[self.rng.gen_range(0..self.charging.len())];
        let drop_labels: Vec<String> = labels.iter().map(|l| self.labels[*l as usize].clone()).collect();
        for ri in 0..f.recs.len() {
            let r = f.recs[ri].clone();
            if r.partner != 255 && !f.copy {
                let gl = if r.gt != 0 && self.inj_ix.contains_key(&self.labels[r.gt as usize]) { r.gt } else { 0 };
                self.settle_add(&r, gl);
                if r.state == ST_OK && !f.lost {
                    let pid = self.w.partners[r.partner as usize].partner_id.clone();
                    let c = self.ours.entry((pid, r.start.div_euclid(DAY) * DAY)).or_default().entry(r.rg).or_insert((0, 0));
                    c.0 += 1;
                    c.1 += if r.rated == NONE { 0 } else { r.rated };
                }
            }
            if self.facts.is_some() {
                if r.state == ST_DROPPED {
                    if drop_labels.iter().any(|l| l.starts_with("INC-GT")) {
                        let v = self.rec_json(&r, ne);
                        let fa = self.facts.as_mut().unwrap();
                        fa.put(json!({"f": "dropped", "labels": drop_labels, "r": v}));
                    }
                } else if r.gt != 0 && !f.lost {
                    let v = self.rec_json(&r, ne);
                    let fa = self.facts.as_mut().unwrap();
                    fa.put(json!({"f": "labelled", "r": v, "copy": f.copy}));
                }
            }
            if r.rated == NONE && r.state == ST_OK && r.gt != 0 && self.rng.gen::<f64>() < 0.7 {
                let rid = self.rid_str(&r, ne, &f.day);
                let pid = if r.partner != 255 { self.w.partners[r.partner as usize].partner_id.clone() } else { String::new() };
                let when = r.start + self.rng.gen_range(2..=40);
                self.log(when, charging_ne, "ERROR", "charging", "RATING_ERROR", &[("record", rid), ("reason", "PARTNER_RATE_NOT_FOUND".into())],
                         &format!("no rate for partner {pid} rating group {}, record forwarded unrated", RGS[r.rg as usize]));
            }
        }
        let mut extra = 0;
        for i in self.active_of("delay") {
            if self.injections[i].ts_list("elements").contains(&label) {
                extra = extra.max((self.injections[i].pf("minutes") * 60.0) as i64);
            }
        }
        // ふだんも、一部のファイルは転送が詰まって遅れる(数分〜2時間。中央値5分)
        if self.rng.gen::<f64>() < LATE_FILE_P {
            extra += (LogNormal::new(300f64.ln(), 1.0).unwrap().sample(&mut self.rng) as i64).min(7200);
        }
        f.due = created + extra;
        let keep_hist = !f.copy && !f.lost;
        let f = Rc::new(f);
        self.outq.entry(ne).or_default().push_back(f.clone());
        if keep_hist {
            // 読み直しのために閉じたファイルを中身ごと残す。残すのは読み直しに使う分だけ(中身ごとなので、5,000 万人・
            // 毎秒 2 万件では 1 時間分で数 GB になり、全部の装置で持ち続けると送り手が落ちた。2026-12-15)。
            // - live: 人が後から読み直しを注入できるので、装置ごとに決めた秒数ぶん(既定 1 時間)
            // - 過去を作るとき: 予定の読み直し(windows つき)の時間帯のファイルだけを、読み直しが起きるまで
            let h = self.history.entry(ne).or_default();
            if self.keep_recent {
                let keep = self.retention.get(&label).copied().unwrap_or(3600);
                h.push_back(f.clone());
                while h.front().map(|x| x.created < created - keep).unwrap_or(false) {
                    h.pop_front();
                }
            } else if let (Some(&(lo, hi)), Some(&at)) = (self.planned_dups.get(&label), self.planned_reread_at.get(&label)) {
                if created <= at && lo <= f.slot && f.slot < hi {
                    h.push_back(f.clone());
                } else if created > at + 3600 {
                    h.clear();
                }
            }
            for i in self.active_of("duplicate") {
                if self.injections[i].ts_list("elements").contains(&label) && !self.injections[i].pb("once") {
                    let when = created + self.rng.gen_range(30..=120);
                    self.copy_later(when, f.clone(), i);
                }
            }
        }
    }

    fn rid_str(&self, r: &Rec, ne: usize, day: &str) -> String {
        format!("{}{}{:09}", self.els[ne].code, &day[2..], r.rid)
    }

    fn rec_json(&self, r: &Rec, ne: usize) -> Value {
        let idx = r.idx as usize;
        let t = self.pop.ty(idx);
        json!({"idx": r.idx, "type": idx % self.pop.b, "msisdn": self.pop.msisdn(idx), "circle": t.circle, "start": r.start,
               "qty": r.qty, "rg": RGS[r.rg as usize], "service": SVCS[r.svc as usize], "tariff": self.tariff_ids[r.tariff as usize],
               "rated": if r.rated == NONE { Value::Null } else { json!(r.rated) }, "expected": r.expected,
               "gt": self.labels[r.gt as usize], "rid": if r.rid > 0 { self.rid_str(r, ne, &ymd(r.start)) } else { String::new() },
               "ne": self.els[ne].label})
    }

    pub(crate) fn copy_later(&mut self, when: i64, f: Rc<LiveFile>, inj: usize) {
        self.copy_no += 1;
        self.copy_src.insert(self.copy_no, f.clone());
        self.copies.push(Reverse((when, self.copy_no, f.ne, inj)));
    }

    fn make_copies(&mut self, t: i64, _msgs: &mut dyn Messages) {
        while let Some(Reverse((when, no, _, inj))) = self.copies.peek().cloned() {
            if when > t {
                break;
            }
            self.copies.pop();
            let orig = self.copy_src.remove(&no).unwrap();
            self.copy_file(&orig, when, inj);
        }
    }

    fn copy_file(&mut self, orig: &LiveFile, when: i64, i: usize) {
        let once = self.injections[i].pb("once");
        let label = self.injections[i].label;
        let mut clones = vec![];
        for r in orig.present() {
            let mut c = r.clone();
            c.gt = label;
            c.rid = 0;
            if c.rated != NONE && c.rated != 0 {
                if !once {
                    let li = self.li(c.idx as usize);
                    self.bal[li] -= c.rated; // 二重に引かれる
                    let lab = self.injections[i].id.clone();
                    self.overcharged(&lab, "duplicate", c.idx as usize, c.rg, c.start, c.rated);
                }
                self.injections[i].add("amount_over_paise", c.rated);
            }
            clones.push(c);
        }
        self.injections[i].add("records_labelled", clones.len() as i64);
        self.injections[i].add("files_affected", 1);
        let mut nf = LiveFile::new(orig.ne, orig.slot);
        let n = clones.len();
        nf.recs = clones;
        nf.copy = true;
        nf.labels.push(label);
        let ne = orig.ne;
        self.close(nf, when);
        // 写しは outq の最後
        let name = self.outq[&ne].back().unwrap().name.clone();
        self.eval_file(when, i, &name);
        if self.facts.is_some() {
            let copy = self.outq[&ne].back().unwrap().clone();
            let pairs: Vec<(Rec, Rec)> = orig.present().cloned().zip(copy.recs.iter().cloned()).collect();
            let mut firsts = vec![];
            for (o, c) in pairs {
                let fa = self.facts.as_ref().unwrap();
                let special = fa.special.map(|(idx, st, q)| idx == o.idx && st == o.start && q == o.qty).unwrap_or(false);
                if !fa.dup_seen.contains(&c.idx) || special {
                    firsts.push((self.rec_json(&o, ne), self.rec_json(&c, ne), special));
                }
                self.facts.as_mut().unwrap().dup_seen.insert(c.idx);
            }
            let fa = self.facts.as_mut().unwrap();
            fa.put(json!({"f": "dup_file", "orig": orig.name, "copy": name, "records": n}));
            for (o, c, s) in firsts {
                fa.put(json!({"f": "dup_pair", "o": o, "c": c, "special": s}));
            }
        }
    }

    pub(crate) fn eval_file(&mut self, t: i64, i: usize, name: &str) {
        let id = self.injections[i].id.clone();
        self.pending_labels.push((t, name.to_string(), json!({"injection_id": id, "event": "file", "source_file": name})));
    }

    // ---------------------------------------------------------------- 送り出し

    pub fn flush(&mut self, t: i64, force: bool, inbox: &mut dyn Inbox, msgs: &mut dyn Messages) {
        for (when, key, v) in std::mem::take(&mut self.pending_labels) {
            self.label_msg(msgs, when, &key, v);
        }
        let stalled: HashSet<String> = self.active_of("stall").iter().flat_map(|i| self.injections[*i].ts_list("elements")).collect();
        let nes: Vec<usize> = self.outq.keys().copied().collect();
        for ne in nes {
            if stalled.contains(&self.els[ne].label) && !force {
                continue;
            }
            // 転送は並べて走るので、遅れたファイルは後のファイルを止めない(届く順番が入れ替わる)
            let q = self.outq.get_mut(&ne).unwrap();
            let (mut ready, keep): (Vec<Rc<LiveFile>>, Vec<Rc<LiveFile>>) = q.drain(..).partition(|f| force || f.due <= t);
            q.extend(keep);
            ready.sort_by_key(|f| (f.due, f.seq));
            for f in ready {
                if f.lost {
                    continue;
                }
                let arrived = if force { t.max(f.due) } else { f.due.max(self.unstalled.get(&ne).copied().unwrap_or(0)) };
                let (body, bads) = self.file_body(&f);
                inbox.put("usage", &f.name, &body, arrived, &self.els[ne].label);
                *self.stats.entry("usage_bad_lines").or_insert(0) += bads.len() as u64;
                // 正解: どの行を、どう壊したか(誰の、いつの、いくらの課金か)。受ける側は退けるが、課金はされている
                for (line, r, how) in bads {
                    let v = json!({"file": f.name, "line": line, "kind": how, "record_id": self.rid_str(&r, ne, &f.day),
                                   "msisdn": self.pop.msisdn(r.idx as usize), "start": ts(r.start),
                                   "rated": if r.rated == NONE { Value::Null } else { json!(r.rated) },
                                   "partner_id": if r.partner != 255 { json!(self.w.partners[r.partner as usize].partner_id) } else { Value::Null },
                                   "rating_group": RGS[r.rg as usize]});
                    match self.facts.as_mut() {
                        Some(fa) => fa.put(json!({"f": "bad_line", "d": v})),
                        None => self.label_msg(msgs, arrived, &f.name, json!({"injection_id": Value::Null, "event": "bad_line", "source_file": f.name, "bad_line": v})),
                    }
                }
                if self.rng.gen::<f64>() < RESEND_P {
                    // 受け取りの確認が返らず、同じファイルをもう一度送る
                    self.resend.push((arrived + self.rng.gen_range(60..=1800), f.clone()));
                }
                *self.stats.entry("usage_files").or_insert(0) += 1;
                *self.stats.entry("usage_records").or_insert(0) += f.present_count() as u64;
                if self.els[ne].fmt == Fmt::Csv {
                    *self.stats.entry("usage_files_csv").or_insert(0) += 1;
                } else {
                    *self.stats.entry("usage_files_fw").or_insert(0) += 1;
                }
            }
        }
        let (due, wait): (Vec<(i64, Rc<LiveFile>)>, Vec<(i64, Rc<LiveFile>)>) =
            std::mem::take(&mut self.resend).into_iter().partition(|(at, _)| force || *at <= t);
        self.resend = wait;
        for (at, f) in due {
            let (body, _) = self.file_body(&f);
            inbox.put("usage", &f.name, &body, if force { t.max(at) } else { at }, &self.els[f.ne].label);
            *self.stats.entry("usage_files_resent").or_insert(0) += 1;
        }
        while let Some(Reverse(MsgOrd(m))) = self.timed.peek() {
            if !force && m.0 > t - self.release_lag {
                break;
            }
            let Reverse(MsgOrd((when, _, topic, key, line_no, value))) = self.timed.pop().unwrap();
            msgs.send(when, topic, &key, line_no, &value);
            *self.stats.entry(topic).or_insert(0) += 1;
        }
        msgs.poll();
    }

    /// 止める前に、開いているファイルを閉じて全部を送る。止まっている(stall の)装置の分も置く。
    pub fn drain(&mut self, inbox: &mut dyn Inbox, msgs: &mut dyn Messages) {
        let t = self.now;
        let nes: Vec<usize> = self.open.keys().copied().collect();
        for ne in nes {
            let f = self.open.remove(&ne).unwrap();
            self.close(f, t);
        }
        self.flush(t, true, inbox, msgs);
    }

    /// ファイルの中身と、混ぜた壊れた行(ファイルの中の行番号、記録、壊し方)
    fn file_body(&self, f: &LiveFile) -> (Vec<u8>, Vec<(usize, Rec, &'static str)>) {
        let e = &self.els[f.ne];
        let skew = self.skew[f.ne];
        let created = ts(f.created + skew);
        let mut out = String::with_capacity(64 + f.recs.len() * 160);
        let pad = |s: &str, w: usize, right: bool| -> String {
            assert!(s.len() <= w, "{s} が {w} 桁を超える");
            if right { format!("{s:>w$}") } else { format!("{s:<w$}") }
        };
        if e.fmt == Fmt::Csv {
            out.push_str(&format!("#HDR,{},{},{},{}\n", f.name, e.host, f.seq, created));
        } else {
            out.push_str(&format!("H{}{}{}{}\n", pad(&f.name, 40, false), pad(&e.host, 40, false), pad(&f.seq.to_string(), 6, true), pad(&created, 20, false)));
        }
        let roam = e.kind == "roaming-mediation";
        let fh = hstr(&f.name);
        let mut bads = vec![];
        for (line, r) in f.present().enumerate() {
            let idx = r.idx as usize;
            let m = self.pop.msisdn(idx);
            let msisdn = if roam { format!("+91{m}") } else if e.fmt == Fmt::Fw { format!("91{m}") } else { m };
            let rid = self.rid_str(r, f.ne, &f.day);
            let rated = if r.rated == NONE { String::new() } else { money(r.rated) };
            let partner = if r.partner != 255 { self.w.partners[r.partner as usize].partner_id.as_str() } else { "" };
            let mut fields = [rid, msisdn, self.pop.imsi(idx), self.pop.imei(idx), SVCS[r.svc as usize].to_string(), ts(r.start + skew),
                              r.qty.to_string(), self.cells[r.cell as usize].clone(), self.tariff_ids[r.tariff as usize].clone(), rated,
                              RGS[r.rg as usize].to_string(), partner.to_string(), self.labels[r.gt as usize].clone()];
            // ごくまれに壊れた行が混ざる(障害の記録には混ぜない。正解の数を変えないため)
            let h = mix64(fh ^ (line as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15));
            let bad = r.gt == 0 && unit(h) < BAD_LINE_P;
            let kind = (mix64(h) % 4) as u8;
            if bad {
                bads.push((line + 2, r.clone(), ["truncated", "empty_msisdn", "bad_quantity", "bad_start_time"][kind as usize]));
            }
            if bad && kind == 1 {
                fields[1] = String::new(); // 番号が空
            } else if bad && kind == 2 {
                fields[6] = "N/A".into(); // 量が数でない
            } else if bad && kind == 3 {
                fields[5] = fields[5].replace('-', "/").replace('T', " ").replace('Z', ""); // 時刻の形が違う
            }
            let at = out.len();
            if e.fmt == Fmt::Csv {
                out.push_str(&fields.join(","));
            } else {
                const W: [(usize, bool); 13] = [(20, false), (13, false), (15, false), (15, false), (7, false), (20, false), (12, true),
                                                 (14, false), (8, false), (10, true), (12, false), (8, false), (8, false)];
                out.push('D');
                for (v, (w, right)) in fields.iter().zip(W) {
                    out.push_str(&pad(v, w, right));
                }
            }
            if bad && kind == 0 {
                let len = out.len() - at;
                out.truncate(at + 10 + (mix64(h ^ 3) as usize) % (len - 10)); // 途中で切れた
            }
            out.push('\n');
        }
        if e.fmt == Fmt::Csv {
            out.push_str(&format!("#TRL,{},{}\n", f.name, f.declared));
        } else {
            out.push_str(&format!("T{}{}\n", pad(&f.name, 40, false), pad(&f.declared.to_string(), 8, true)));
        }
        (out.into_bytes(), bads)
    }

    // ---------------------------------------------------------------- 精算と同期

    fn settle_add(&mut self, r: &Rec, label: u16) {
        let pid = self.w.partners[r.partner as usize].partner_id.clone();
        let day = r.start.div_euclid(DAY) * DAY;
        let amt = if r.rated != NONE && r.state == ST_OK { r.rated } else { r.expected };
        let lab = if label != 0 { self.labels[label as usize].clone() } else { String::new() };
        let c = self.settle.entry((pid, day)).or_default().entry(r.rg).or_insert((0, 0, vec![]));
        c.0 += 1;
        c.1 += amt;
        if !lab.is_empty() && !c.2.contains(&lab) {
            c.2.push(lab);
        }
    }

    /// 精算ファイル(相手先ごと・利用日ごと)を、届く時刻(利用日の翌日 02:00)が来たものから置く。
    pub fn settlement(&mut self, t: i64, inbox: &mut dyn Inbox, msgs: &mut dyn Messages) {
        let due: Vec<(String, i64)> = self.settle.keys().filter(|k| k.1 + SETTLEMENT_DELAY_S <= t).cloned().collect();
        for key in due {
            let rows = self.settle.remove(&key).unwrap();
            let ours = self.ours.remove(&key).unwrap_or_default();
            let at = key.1 + SETTLEMENT_DELAY_S;
            let at = if self.facts.is_some() { at } else { t };
            self.put_settlement(&key.0, key.1, &rows, &ours, at, inbox, msgs);
        }
    }

    pub fn put_settlement(&mut self, pid: &str, day: i64, rows: &BTreeMap<u8, (i64, i64, Vec<String>)>, ours: &BTreeMap<u8, (i64, i64)>,
                          at: i64, inbox: &mut dyn Inbox, msgs: &mut dyn Messages) {
        let name = format!("STL_{pid}_{}.csv", ymd(day));
        let date = ymd_dash(day);
        let mut body = format!("#HDR,{name},{pid},{date}\n");
        // 相手先の額は相手先の通貨(SDR)で計算して換算するので、為替と端数で、日ごとに ±0.4% ほどずれる
        let fx = (unit(mix64(hstr(pid) ^ day as u64)) * 2.0 - 1.0) * 0.004;
        for (rg, (c, a, _)) in rows {
            let a = *a + (*a as f64 * fx).round() as i64;
            body.push_str(&format!("{pid},{date},roaming,{},{c},{}\n", RGS[*rg as usize], money(a)));
        }
        body.push_str(&format!("#TRL,{name},{}\n", rows.len()));
        inbox.put("settlement", &name, body.as_bytes(), at, "");
        *self.stats.entry("settlement_files").or_insert(0) += 1;
        *self.stats.entry("settlement_lines").or_insert(0) += rows.len() as u64;
        if let Some(fa) = self.facts.as_mut() {
            for (rg, (c, a, _)) in rows {
                let mine = ours.get(rg).copied().unwrap_or((0, 0));
                if mine.0 != *c || mine.1 != *a {
                    fa.put(json!({"f": "settlement_mismatch", "file": name, "partner_id": pid, "usage_date": date, "rating_group": RGS[*rg as usize],
                                  "partner_count": c, "partner_amount": a, "our_count": mine.0, "our_amount": mine.1, "arrives_at": ts(at)}));
                }
            }
        }
        let mut labs: Vec<String> = rows.values().flat_map(|c| c.2.iter().cloned()).collect();
        labs.sort();
        labs.dedup();
        for l in labs {
            if let Some(&i) = self.inj_ix.get(&l) {
                let id = self.injections[i].id.clone();
                self.label_msg(msgs, at, &name, json!({"injection_id": id, "event": "file", "source_file": name}));
            }
        }
    }

    fn partner_sync(&mut self, t: i64) {
        if !self.leader {
            return;
        }
        for p in 0..self.w.partners.len() {
            let pid = self.w.partners[p].partner_id.clone();
            let nxt = match self.next_sync.get(&pid) {
                None => {
                    let r = self.rng.gen_range(0..PARTNER_SYNC_S);
                    self.next_sync.insert(pid, t + r);
                    continue;
                }
                Some(n) => *n,
            };
            if t < nxt {
                continue;
            }
            let failed = self.active_of("partner-gap").iter().any(|i| self.injections[*i].ts_str("partner_id") == pid && self.injections[*i].pb("unrated"));
            let roam = self.roam[0];
            self.log(t, roam, if failed { "ERROR" } else { "INFO" }, "mediation", "PARTNER_SYNC",
                     &[("partner", pid.clone()), ("status", if failed { "FAILED" } else { "OK" }.into())],
                     if failed { "partner rate sheet sync failed: remote closed connection" } else { "partner rate sheet in sync" });
            self.next_sync.insert(pid, t + if failed { PARTNER_SYNC_FAILED_S } else { PARTNER_SYNC_S });
        }
    }

    // ---------------------------------------------------------------- ふだんのログ

    fn noise_line(&mut self, t: i64) -> (String, String) {
        let w = self.w.clone();
        let rng = &mut self.rng;
        let pick = |rng: &mut SmallRng, v: &Vec<String>| v[rng.gen_range(0..v.len())].clone();
        let k: f64 = rng.gen();
        let ips = &w.peer_ips;
        let sec = &w.secrets;
        let (ne, level, comp, event, attrs, msg): (usize, &str, &str, &str, Vec<(&str, String)>, String);
        let any = |rng: &mut SmallRng, v: &Vec<usize>| v[rng.gen_range(0..v.len())];
        if k < 0.30 {
            ne = any(rng, &self.noise_all);
            let e = &self.els[ne];
            let c = if e.kind == "charging" || e.kind == "config-release" { "charging" } else { "mediation" };
            (level, comp, event, attrs, msg) = ("INFO", c, "HEARTBEAT", vec![("uptime_s", rng.gen_range(1000..=4_000_000).to_string())], "alive".into());
        } else if k < 0.42 {
            ne = any(rng, &self.noise_med);
            (level, comp, event, attrs, msg) = ("INFO", "mediation", "QUEUE_DEPTH", vec![("depth", rng.gen_range(0..=900).to_string())], "input queue sampled".into());
        } else if k < 0.52 {
            ne = any(rng, &self.noise_all);
            let lv = if rng.gen::<f64>() < 0.2 { "WARN" } else { "INFO" };
            let c = if self.els[ne].fmt != Fmt::None { "mediation" } else { "charging" };
            (level, comp, event, attrs, msg) = (lv, c, "DISK_USAGE", vec![("mount", "/var/spool".into()), ("used_pct", rng.gen_range(31..=93).to_string())], "disk usage sampled".into());
        } else if k < 0.62 {
            ne = any(rng, &self.noise_med);
            let peer = pick(rng, ips);
            let att = rng.gen_range(1..=4).to_string();
            let h = pick(rng, &self.hosts);
            (level, comp, event, attrs, msg) = ("WARN", "mediation", "UPSTREAM_RECONNECT", vec![("peer", peer), ("attempt", att)],
                format!("connection to {h} reset, reconnecting from {}", self.els[ne].ip));
        } else if k < 0.72 {
            ne = any(rng, &self.charging);
            let s = &w.types[rng.gen_range(0..w.types.len())].msisdn;
            let el = rng.gen_range(800..=5000).to_string();
            let ip = pick(rng, ips);
            (level, comp, event, attrs, msg) = ("WARN", "charging", "BALANCE_QUERY_TIMEOUT", vec![("msisdn", s.clone()), ("elapsed_ms", el)],
                format!("balance query for subscriber {s} timed out, client {ip}"));
        } else if k < 0.80 {
            ne = any(rng, &self.noise_med);
            let c = pick(rng, &w.cells);
            (level, comp, event, attrs, msg) = ("WARN", "mediation", "CELL_LOOKUP_MISS", vec![("cell", c)], "cell not found in site table, record enriched with default site".into());
        } else if k < 0.86 {
            ne = any(rng, &self.charging);
            let el = rng.gen_range(300..=4000).to_string();
            let h = pick(rng, &self.hosts);
            (level, comp, event, attrs, msg) = ("INFO", "charging", "DB_SLOW_QUERY", vec![("elapsed_ms", el)], format!("slow query on {h} (balance_ledger)"));
        } else if k < 0.90 {
            ne = any(rng, &self.noise_med);
            let peer = pick(rng, ips);
            let pw = pick(rng, &sec.passwords);
            let dom = w.extra_hosts[0].split_once('.').map(|x| x.1).unwrap_or("");
            let dom = dom.split_once('.').map(|x| x.1).unwrap_or(dom).to_string();
            (level, comp, event, attrs, msg) = ("INFO", "mediation", "SFTP_PUSH", vec![("peer", peer)], format!("sftp push to sftp-01.del.{dom} user=medsvc password={pw} ok"));
        } else if k < 0.935 {
            ne = any(rng, &self.charging);
            let st = [200, 200, 200, 401, 503][rng.gen_range(0..5)].to_string();
            let key = pick(rng, &sec.api_keys);
            let ip = pick(rng, ips);
            (level, comp, event, attrs, msg) = ("DEBUG", "charging", "API_CALL", vec![("path", "/v2/rating/quote".into()), ("status", st)],
                format!("upstream call with api_key={key} from {ip}"));
        } else if k < 0.965 {
            let mut cands = self.charging.clone();
            cands.push(self.cfg_ne);
            ne = any(rng, &cands);
            let tok = pick(rng, &sec.bearer_tokens);
            let ip = pick(rng, ips);
            (level, comp, event, attrs, msg) = ("DEBUG", "charging", "HTTP_TRACE", vec![("method", "POST".into())],
                format!("request headers: Authorization: Bearer {tok} X-Forwarded-For: {ip}"));
        } else if k < 0.985 {
            ne = any(rng, &self.noise_med);
            let kid = format!("k{}", rng.gen_range(1..=40));
            let s = pick(rng, &sec.secrets);
            (level, comp, event, attrs, msg) = ("INFO", "mediation", "VAULT_FETCH", vec![("key_id", kid)], format!("fetched signing material secret={s} for partner export"));
        } else {
            ne = any(rng, &self.charging);
            let s = &w.types[rng.gen_range(0..w.types.len())].msisdn;
            let tok = pick(rng, &sec.tokens);
            let ip = pick(rng, ips);
            (level, comp, event, attrs, msg) = ("INFO", "charging", "SELFCARE_SESSION", vec![("channel", "app".into())],
                format!("session opened token={tok} for {s} from {ip}"));
        }
        let e = &self.els[ne];
        let kv: String = attrs.iter().map(|(k, v)| format!(" {k}={v}")).collect();
        (e.host.clone(), format!("{} host={} ip={} level={level} comp={comp} event={event}{kv} msg=\"{msg}\"", ts(t + self.skew[ne]), e.host, e.ip))
    }
}

/// 装置の時計のずれ(秒)。交換機・SMSC・ゲートウェイは、多くは NTP で ±2 秒、15% はずれたまま(±60 秒)。
/// 課金、設定、ローミングの中継(IT のシステム)は合っている。装置の名前から決まる。
pub fn clock_skew(e: &Ne) -> i64 {
    if !matches!(e.kind.as_str(), "data-gateway" | "voice-mediation" | "sms-mediation") {
        return 0;
    }
    let h = mix64(hstr(&e.label));
    if unit(h) < 0.85 { (unit(mix64(h ^ 1)) * 5.0 - 2.5) as i64 } else { (unit(mix64(h ^ 2)) * 120.0 - 60.0) as i64 }
}

/// 1回の量。たくさん使う人(heavy)は、データの量が中央値で 25 倍、上限も 10 倍(数十 GB の動画の視聴など)。
pub fn draw_quantity(rng: &mut SmallRng, rg: u8, heavy: bool) -> i64 {
    let data = matches!(rg, RG_DEFAULT | RG_ZR_SOCIAL | RG_ZR_EDU) && heavy;
    let ln = |rng: &mut SmallRng, median: f64, sigma: f64, lo: i64, hi: i64| -> i64 {
        let (median, hi) = if data { (median * HEAVY_FACTOR, hi * 10) } else { (median, hi) };
        let v = LogNormal::new(median.ln(), sigma).unwrap().sample(rng) as i64;
        v.clamp(lo, hi)
    };
    match rg {
        RG_LOCAL | RG_STD => ln(rng, 95.0, 0.9, 3, 3600),
        RG_SMS | RG_ROAM_SMS => 1,
        RG_DEFAULT => ln(rng, 30000.0, 1.1, 50, 3_000_000),
        RG_ZR_SOCIAL => ln(rng, 18000.0, 1.0, 50, 2_000_000),
        RG_ZR_EDU => ln(rng, 40000.0, 0.9, 50, 2_000_000),
        RG_ROAM_VOICE => ln(rng, 120.0, 0.8, 5, 3600),
        RG_ROAM_DATA => ln(rng, 9000.0, 1.0, 50, 800_000),
        _ => unreachable!(),
    }
}

