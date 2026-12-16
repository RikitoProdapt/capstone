//! 世界(Python の `opsim.generate` が書き出す world.json)と、そこから計算で出すもの:
//! 加入者の全体(型と写し)、装置の写し、量の形(Mixer)、料金設定の版の帳面。

use rand::seq::SliceRandom;
use rand::{Rng, SeedableRng};
use rand::rngs::SmallRng;
use serde::Deserialize;
use std::collections::HashMap;

pub const DAY: i64 = 86400;
pub const IST_OFFSET: i64 = 19800;
pub const HOURS: usize = 168;

// ---------------------------------------------------------------- 料金の区分と種類

pub const RGS: [&str; 9] = ["local", "std", "sms", "default", "zr-social", "zr-edu", "roam-voice", "roam-data", "roam-sms"];
pub const RG_LOCAL: u8 = 0;
pub const RG_STD: u8 = 1;
pub const RG_SMS: u8 = 2;
pub const RG_DEFAULT: u8 = 3;
pub const RG_ZR_SOCIAL: u8 = 4;
pub const RG_ZR_EDU: u8 = 5;
pub const RG_ROAM_VOICE: u8 = 6;
pub const RG_ROAM_DATA: u8 = 7;
pub const RG_ROAM_SMS: u8 = 8;

pub fn rg_of(name: &str) -> u8 {
    RGS.iter().position(|x| *x == name).unwrap_or_else(|| panic!("知らない料金の区分 {name}")) as u8
}

pub const SVCS: [&str; 4] = ["voice", "sms", "data", "roaming"];
pub const SVC_VOICE: u8 = 0;
pub const SVC_SMS: u8 = 1;
pub const SVC_DATA: u8 = 2;
pub const SVC_ROAMING: u8 = 3;

/// 料金表: 区分ごとの (単位, 単価パイサ) と、0 円の区分(ビット)。
#[derive(Clone, Debug, PartialEq)]
pub struct Rates {
    pub unit: [(i64, i64); 9],
    pub zero: u16,
}

impl Rates {
    pub fn amount(&self, rg: u8, qty: i64) -> i64 {
        if self.zero & (1 << rg) != 0 {
            return 0;
        }
        let (u, p) = self.unit[rg as usize];
        (qty + u - 1) / u * p
    }
    pub fn is_zero(&self, rg: u8) -> bool {
        self.zero & (1 << rg) != 0
    }
}

// ---------------------------------------------------------------- world.json

#[derive(Deserialize, Clone)]
pub struct TypeSub {
    pub idx: usize,
    pub msisdn: String,
    pub imsi: String,
    pub imei: String,
    pub account_no: String,
    pub name: String,
    pub address: String,
    pub id_doc_no: String,
    pub circle: String,
    pub tariff_id: String,
    pub activation_date: String,
    pub status: String,
    pub email: String,
    pub segment: String,
    pub preferred_channel: String,
    pub src_ref: String,
    pub home_cluster: String,
    pub cells: [String; 3],
    pub activity: f64,
    pub mix: [f64; 3],
    pub roam_p: f64,
    pub monthly: f64,
}

#[derive(Deserialize, Clone)]
pub struct CircleIn {
    pub code: String,
    pub city: String,
    pub prefixes: Vec<String>,
}

#[derive(Deserialize, Clone)]
pub struct ElementIn {
    pub host: String,
    pub ip: String,
    pub kind: String,
    pub fmt: String,
    pub circles: Vec<String>,
    pub code: String,
    pub rotation_s: i64,
}

#[derive(Deserialize, Clone)]
pub struct PartnerIn {
    pub partner_id: String,
    pub cells: Vec<String>,
    pub weight: f64,
}

#[derive(Deserialize, Clone)]
pub struct TariffIn {
    pub tariff_id: String,
    pub rates: HashMap<String, (i64, i64)>,
    pub zero_rated: Vec<String>,
}

#[derive(Deserialize, Clone)]
pub struct ReleaseIn {
    pub tariff_id: String,
    pub config_version: i64,
    pub released_at: String,
    pub released_by: String,
    #[serde(default)]
    pub change_ref: String,
    #[serde(default)]
    pub note: String,
    pub rates: HashMap<String, RateIn>,
    pub zero_rated_groups: Vec<String>,
}

#[derive(Deserialize, Clone)]
pub struct RateIn {
    pub unit_size: i64,
    pub price_per_unit: serde_json::Value,
}

#[derive(Deserialize, Clone, Default)]
pub struct Secrets {
    pub api_keys: Vec<String>,
    pub passwords: Vec<String>,
    pub bearer_tokens: Vec<String>,
    pub secrets: Vec<String>,
    pub tokens: Vec<String>,
}

#[derive(Deserialize, Clone, Default)]
pub struct Plan {
    #[serde(default)]
    pub schedule: Vec<serde_json::Value>,
    #[serde(default)]
    pub retention: HashMap<String, i64>,
    #[serde(default)]
    pub plan_199: Option<serde_json::Value>,
    #[serde(default)]
    pub tariff_label: HashMap<String, String>,
}

#[derive(Deserialize, Clone)]
pub struct WorldIn {
    pub seed: u64,
    pub win_start: i64,
    pub win_end: i64,
    pub peak_rate: f64,
    pub subscribers_total: usize,
    pub replicas: usize,
    pub file_records: usize,
    pub types: Vec<TypeSub>,
    pub circles: Vec<CircleIn>,
    pub elements: Vec<ElementIn>,
    pub partners: Vec<PartnerIn>,
    pub tariffs: Vec<TariffIn>,
    pub releases: Vec<ReleaseIn>,
    pub cluster_cells: HashMap<String, Vec<String>>,
    /// クラスタ → 種類(sms / call / internet)→ 週の中の 168 時間の形(平均で割ったもの)
    pub shape: HashMap<String, HashMap<String, Vec<f64>>>,
    pub cells: Vec<String>,
    pub peer_ips: Vec<String>,
    pub extra_hosts: Vec<String>,
    pub secrets: Secrets,
    pub names: Names,
    #[serde(default)]
    pub plan: Plan,
    /// 型の加入者の、期間の始まりの残高(パイサ)
    pub opening: Vec<i64>,
    /// 苦情の材料にする加入者(型の番号): その人のチャージを控える
    #[serde(default)]
    pub watch: Vec<usize>,
    /// セル1つあたりの写しの数(本番の人数のとき、セルも人数に合わせて増やす。1 なら増やさない)
    #[serde(default = "one")]
    pub cell_variants: usize,
    /// 流し続けの送り手が苦情を書く材料(opsim.complaints.kit)
    #[serde(default)]
    pub complaint_kit: Kit,
}

#[derive(Deserialize, Clone, Default)]
pub struct Kit {
    #[serde(default)]
    pub general: Vec<KitLine>,
    #[serde(default)]
    pub subjects: HashMap<String, String>,
    #[serde(default)]
    pub injections: Vec<String>,
    #[serde(default)]
    pub plans: HashMap<String, KitPlan>,
}

#[derive(Deserialize, Clone)]
pub struct KitLine {
    pub intent: String,
    pub text: String,
}

#[derive(Deserialize, Clone)]
pub struct KitPlan {
    pub name: String,
    pub pack_price: i64,
}

/// 加入者の氏名・住所・メール・身分証の番号(台帳と同じもの)
pub struct Person {
    pub name: String,
    pub address: String,
    pub email: String,
    pub id_doc: String,
}

fn one() -> usize {
    1
}

/// 決まった値から作る乱数(同じ入力からは同じ値。状態を持たずに、加入者・装置・ファイルごとの性質を決める)
pub fn mix64(mut x: u64) -> u64 {
    x ^= x >> 30;
    x = x.wrapping_mul(0xbf58_476d_1ce4_e5b9);
    x ^= x >> 27;
    x = x.wrapping_mul(0x94d0_49bb_1331_11eb);
    x ^ (x >> 31)
}

pub fn hstr(s: &str) -> u64 {
    s.bytes().fold(0xcbf2_9ce4_8422_2325u64, |h, b| (h ^ b as u64).wrapping_mul(0x0100_0000_01b3))
}

/// [0, 1) の数にする
pub fn unit(h: u64) -> f64 {
    (h >> 11) as f64 / (1u64 << 53) as f64
}

#[derive(Deserialize, Clone, Default)]
pub struct Names {
    pub first: Vec<String>,
    pub last: Vec<String>,
    pub streets: Vec<String>,
}

pub fn load_world(path: &std::path::Path) -> WorldIn {
    let raw = std::fs::read(path).unwrap_or_else(|e| panic!("{} を読めない: {e}", path.display()));
    serde_json::from_slice(&raw).unwrap_or_else(|e| panic!("{} の形が違う: {e}", path.display()))
}

pub fn to_paise(v: &serde_json::Value) -> i64 {
    let s = match v {
        serde_json::Value::String(s) => s.clone(),
        other => other.to_string(),
    };
    let s = s.trim();
    let (neg, s) = if let Some(r) = s.strip_prefix('-') { (true, r) } else { (false, s) };
    let (whole, frac) = s.split_once('.').unwrap_or((s, ""));
    let mut f = frac.to_string();
    f.push_str("00");
    let v = whole.parse::<i64>().unwrap_or(0) * 100 + f[..2].parse::<i64>().unwrap_or(0);
    if neg { -v } else { v }
}

pub fn rates_from(map: &HashMap<String, (i64, i64)>, zero: &[String]) -> Rates {
    let mut unit = [(1, 0); 9];
    for (k, v) in map {
        unit[rg_of(k) as usize] = *v;
    }
    let mut z = 0u16;
    for k in zero {
        z |= 1 << rg_of(k);
    }
    Rates { unit, zero: z }
}

// ---------------------------------------------------------------- 時刻と金額

pub fn civil(t: i64) -> (i64, u32, u32, u32, u32, u32) {
    let days = t.div_euclid(DAY);
    let secs = t.rem_euclid(DAY);
    // Howard Hinnant の civil_from_days
    let z = days + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    let y = if m <= 2 { y + 1 } else { y };
    (y, m, d, (secs / 3600) as u32, ((secs % 3600) / 60) as u32, (secs % 60) as u32)
}

pub fn ts(t: i64) -> String {
    let (y, m, d, hh, mm, ss) = civil(t);
    format!("{y:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}Z")
}

pub fn ymd(t: i64) -> String {
    let (y, m, d, ..) = civil(t);
    format!("{y:04}{m:02}{d:02}")
}

pub fn ymd_dash(t: i64) -> String {
    let (y, m, d, ..) = civil(t);
    format!("{y:04}-{m:02}-{d:02}")
}

pub fn days_from_civil(y: i64, m: u32, d: u32) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let mp = if m > 2 { m - 3 } else { m + 9 } as i64;
    let doy = (153 * mp + 2) / 5 + d as i64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

/// `YYYY-MM-DDTHH:MM:SSZ` か `YYYY-MM-DD` → UTC の秒
pub fn to_epoch(s: &str) -> i64 {
    let y: i64 = s[0..4].parse().unwrap();
    let m: u32 = s[5..7].parse().unwrap();
    let d: u32 = s[8..10].parse().unwrap();
    let mut t = days_from_civil(y, m, d) * DAY;
    if s.len() >= 19 {
        t += s[11..13].parse::<i64>().unwrap() * 3600 + s[14..16].parse::<i64>().unwrap() * 60 + s[17..19].parse::<i64>().unwrap();
    }
    t
}

pub fn money(p: i64) -> String {
    let sign = if p < 0 { "-" } else { "" };
    let a = p.abs();
    format!("{sign}{}.{:02}", a / 100, a % 100)
}

pub fn luhn(digits: &str) -> char {
    let mut total = 0u32;
    for (i, ch) in digits.chars().rev().enumerate() {
        let mut d = ch.to_digit(10).unwrap();
        if i % 2 == 0 {
            d *= 2;
            if d > 9 {
                d -= 9;
            }
        }
        total += d;
    }
    char::from_digit((10 - total % 10) % 10, 10).unwrap()
}

// ---------------------------------------------------------------- 加入者の全体

pub const SERIAL: usize = 1_000_000;
const MULT: usize = 7919;

/// 加入者は「型」(world.json の types)と、番号 idx から計算で出す写し。
/// 型は `idx % B`、写しの番号は `k = idx / B`(0 は型そのもの)。写し r の装置は `k % R`。
pub struct Population {
    pub b: usize,
    pub n: usize,
    pub r: usize,
    pub types: Vec<TypeSub>,
    pos: Vec<usize>,
    bc: HashMap<String, usize>,
    pub extra: Vec<(String, Vec<String>)>, // サークル → 足した番号帯(先頭4桁)
    extra_ix: HashMap<String, usize>,
}

impl Population {
    pub fn new(w: &WorldIn) -> Population {
        let b = w.types.len();
        let n = w.subscribers_total.max(b);
        let r = w.replicas.max(1);
        let mut pos = Vec::with_capacity(b);
        let mut bc: HashMap<String, usize> = HashMap::new();
        for s in &w.types {
            let c = bc.entry(s.circle.clone()).or_insert(0);
            pos.push(*c);
            *c += 1;
        }
        let used: std::collections::HashSet<String> = w.circles.iter().flat_map(|c| c.prefixes.iter().cloned()).collect();
        let mut pool: Vec<String> = (6000..10000).map(|x| x.to_string()).filter(|x| !used.contains(x)).collect();
        let mut rng = SmallRng::seed_from_u64(w.seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ 0x706f70);
        pool.shuffle(&mut rng);
        let kmax = (n + b - 1) / b - 1;
        let mut codes: Vec<&String> = w.circles.iter().map(|c| &c.code).collect();
        codes.sort();
        let mut extra = Vec::new();
        let mut extra_ix = HashMap::new();
        for c in codes {
            let cnt = *bc.get(c).unwrap_or(&0);
            let need = if kmax > 0 { (kmax * cnt + SERIAL - 1) / SERIAL } else { 0 };
            let mut ps: Vec<String> = (0..need).map(|_| pool.pop().expect("番号帯が足りない")).collect();
            ps.sort();
            extra_ix.insert(c.clone(), extra.len());
            extra.push((c.clone(), ps));
        }
        Population { b, n, r, types: w.types.clone(), pos, bc, extra, extra_ix }
    }

    pub fn copies(&self, b: usize) -> usize {
        if b >= self.n { 0 } else { (self.n - b + self.b - 1) / self.b }
    }
    pub fn max_copies(&self) -> usize {
        self.copies(0)
    }
    /// 型 b の写しのうち、受け持ち s(S のうち)の数
    pub fn owned(&self, b: usize, s: usize, ss: usize) -> usize {
        let c = self.copies(b);
        if c > s { (c - 1 - s) / ss + 1 } else { 0 }
    }
    pub fn ty(&self, idx: usize) -> &TypeSub {
        &self.types[idx % self.b]
    }
    pub fn msisdn(&self, idx: usize) -> String {
        let (b, k) = (idx % self.b, idx / self.b);
        let t = &self.types[b];
        if k == 0 {
            return t.msisdn.clone();
        }
        let j = (k - 1) * self.bc[&t.circle] + self.pos[b];
        let ps = &self.extra[self.extra_ix[&t.circle]].1;
        format!("{}{:06}", ps[j / SERIAL], (j % SERIAL * MULT + 12345) % SERIAL)
    }
    pub fn imsi(&self, idx: usize) -> String {
        if idx < self.b {
            return self.types[idx].imsi.clone();
        }
        format!("40499{:010}", (idx as u64 * 7 + 3) % 10_000_000_000)
    }
    pub fn imei(&self, idx: usize) -> String {
        if idx < self.b {
            return self.types[idx].imei.clone();
        }
        let body = format!("86{:06}{:06}", idx / SERIAL % SERIAL, idx % SERIAL);
        let c = luhn(&body);
        format!("{body}{c}")
    }
    pub fn opening(&self, idx: usize) -> i64 {
        (((idx as u64).wrapping_mul(2654435761) % 146 + 5) * 100) as i64
    }
    pub fn number_series(&self, w: &WorldIn) -> Vec<(String, String)> {
        let mut out: Vec<(String, String)> = Vec::new();
        for c in &w.circles {
            for p in &c.prefixes {
                out.push((p.clone(), c.code.clone()));
            }
        }
        for (c, ps) in &self.extra {
            for p in ps {
                out.push((p.clone(), c.clone()));
            }
        }
        out
    }
    /// 台帳(subscribers.csv)の1行。写しの氏名・住所・身分証などは idx から作る(本物らしい形の合成)。
    /// 氏名・住所・メール・身分証の番号。型の加入者は world.json のまま、写しは番号から作る。
    pub fn person(&self, idx: usize, w: &WorldIn, city: &HashMap<String, String>) -> Person {
        let t = &self.types[idx % self.b];
        if idx < self.b {
            return Person { name: t.name.clone(), address: t.address.clone(), email: t.email.clone(), id_doc: t.id_doc_no.clone() };
        }
        let h = ((idx as u64).wrapping_mul(2654435761) % (1u64 << 32)) as usize;
        let nm = &w.names;
        let name = format!("{} {}", nm.first[h % nm.first.len()], nm.last[(h >> 8) % nm.last.len()]);
        let address = format!("{}, {}, {}-{}, PIN {}", h % 480 + 1, nm.streets[(h >> 4) % nm.streets.len()],
                              city[&t.circle], (h >> 12) % 60 + 1, 110000 + h % 745000);
        let email = format!("{}.{}@mail.example", name.to_lowercase().replace(' ', "."), idx);
        Person { name, address, email, id_doc: format!("1{idx:011}") }
    }

    pub fn ledger_row(&self, idx: usize, w: &WorldIn, city: &HashMap<String, String>) -> String {
        let t = &self.types[idx % self.b];
        let p = self.person(idx, w, city);
        let row: Vec<String> = if idx < self.b {
            vec![t.msisdn.clone(), t.imsi.clone(), t.imei.clone(), t.account_no.clone(), p.name, p.address,
                 p.id_doc, t.circle.clone(), t.tariff_id.clone(), t.activation_date.clone(), t.status.clone(),
                 p.email, t.segment.clone(), t.preferred_channel.clone(), t.src_ref.clone()]
        } else {
            vec![self.msisdn(idx), self.imsi(idx), self.imei(idx), format!("PPB{idx:010}"), p.name, p.address,
                 p.id_doc, t.circle.clone(), t.tariff_id.clone(), t.activation_date.clone(), t.status.clone(),
                 p.email, t.segment.clone(), t.preferred_channel.clone(), format!("{}-{}", t.src_ref, idx / self.b)]
        };
        row.iter().map(|v| csv_field(v)).collect::<Vec<_>>().join(",")
    }
}

pub fn csv_field(v: &str) -> String {
    if v.contains(',') || v.contains('"') || v.contains('\n') {
        format!("\"{}\"", v.replace('"', "\"\""))
    } else {
        v.to_string()
    }
}

// ---------------------------------------------------------------- 装置

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Fmt {
    Csv,
    Fw,
    None,
}

#[derive(Clone, Debug)]
pub struct Ne {
    pub host: String,
    pub ip: String,
    pub kind: String,
    pub fmt: Fmt,
    pub circles: Vec<String>,
    pub code: String,
    pub rotation: i64,
    pub label: String,
    pub replica: usize,
}

/// 装置の一覧。中継の装置(ファイルを出すもの)は R 台ずつの写しを持つ。写し 0 は元の名前のまま。
pub fn element_replicas(w: &WorldIn, r: usize) -> Vec<Ne> {
    let mut out = Vec::new();
    for e in &w.elements {
        let fmt = match e.fmt.as_str() {
            "csv" => Fmt::Csv,
            "fw" => Fmt::Fw,
            _ => Fmt::None,
        };
        let (label, rest) = e.host.split_once('.').unwrap();
        out.push(Ne {
            host: e.host.clone(), ip: e.ip.clone(), kind: e.kind.clone(), fmt, circles: e.circles.clone(),
            code: e.code.clone(), rotation: e.rotation_s, label: label.to_string(), replica: 0,
        });
        if fmt == Fmt::None {
            continue;
        }
        let parts: Vec<&str> = e.ip.split('.').collect();
        for k in 1..r {
            out.push(Ne {
                host: format!("{label}-r{k}.{rest}"),
                ip: format!("10.{}.{}.{}", 100 + k, parts[2], parts[3]),
                kind: e.kind.clone(), fmt, circles: e.circles.clone(),
                code: format!("{}{:X}", e.code, k), rotation: e.rotation_s,
                label: format!("{label}-r{k}"), replica: k,
            });
        }
    }
    out
}

// ---------------------------------------------------------------- 量の形

fn kind_of(svc: u8) -> &'static str {
    match svc {
        SVC_VOICE => "call",
        SVC_SMS => "sms",
        _ => "internet",
    }
}

pub struct Group {
    pub svc: u8,
    pub idx: Vec<u32>,
    pub cum: Vec<f64>,
}

/// 誰が、何を、いつ使うか。(クラスタ, 種類)ごとに、型を「活動量 × その種類の割合 × 受け持つ写しの数」で引く。
/// 時間ごとの強さは、そのクラスタのミラノの区画の、その種類の週の中の形。
pub struct Mixer {
    pub groups: Vec<Group>,
    by_how: Vec<(Vec<f64>, f64)>,
    peak: f64,
}

impl Mixer {
    pub fn new(w: &WorldIn, pop: &Population, shard: usize, shards: usize) -> Mixer {
        let mut map: std::collections::BTreeMap<(String, u8), Group> = std::collections::BTreeMap::new();
        for s in &w.types {
            let n = pop.owned(s.idx, shard, shards) as f64;
            if s.activity <= 0.0 || n <= 0.0 {
                continue;
            }
            let r = s.roam_p;
            let ps = [(SVC_VOICE, (1.0 - r) * s.mix[0]), (SVC_SMS, (1.0 - r) * s.mix[1]), (SVC_DATA, (1.0 - r) * s.mix[2]), (SVC_ROAMING, r)];
            for (svc, p) in ps {
                if p <= 0.0 {
                    continue;
                }
                let g = map.entry((s.home_cluster.clone(), svc)).or_insert(Group { svc, idx: vec![], cum: vec![] });
                let last = g.cum.last().copied().unwrap_or(0.0);
                g.idx.push(s.idx as u32);
                g.cum.push(last + s.activity * p * n);
            }
        }
        let keys: Vec<(String, u8)> = map.keys().cloned().collect();
        let groups: Vec<Group> = map.into_values().collect();
        let mut by_how = Vec::with_capacity(HOURS);
        for how in 0..HOURS {
            let mut cum = Vec::with_capacity(groups.len());
            let mut tot = 0.0;
            for (i, g) in groups.iter().enumerate() {
                let shape = &w.shape[&keys[i].0][kind_of(g.svc)];
                tot += g.cum.last().unwrap() * shape[how];
                cum.push(tot);
            }
            by_how.push((cum, tot));
        }
        let peak = by_how.iter().map(|x| x.1).fold(0.0, f64::max);
        Mixer { groups, by_how, peak }
    }

    pub fn how(t: i64) -> usize {
        let local = t + IST_OFFSET;
        ((((local.div_euclid(DAY)) + 3).rem_euclid(7)) * 24 + local.rem_euclid(DAY) / 3600) as usize
    }

    /// その時刻の量。週でいちばん多い時間を 1 とする。
    pub fn level(&self, t: i64) -> f64 {
        if self.peak <= 0.0 { 0.0 } else { self.by_how[Self::how(t)].1 / self.peak }
    }

    /// → (型, 種類, 組)
    pub fn pick(&self, rng: &mut SmallRng, t: i64) -> (usize, u8, usize) {
        let (cum, tot) = &self.by_how[Self::how(t)];
        let ci = bisect(cum, rng.gen::<f64>() * tot).min(cum.len() - 1);
        (self.pick_in(rng, ci), self.groups[ci].svc, ci)
    }

    pub fn pick_in(&self, rng: &mut SmallRng, ci: usize) -> usize {
        let g = &self.groups[ci];
        let i = bisect(&g.cum, rng.gen::<f64>() * g.cum.last().unwrap()).min(g.idx.len() - 1);
        g.idx[i] as usize
    }
}

/// Python の bisect.bisect_right
pub fn bisect(a: &[f64], x: f64) -> usize {
    a.partition_point(|v| *v <= x)
}

// ---------------------------------------------------------------- 料金設定の版の帳面

#[derive(Clone)]
pub struct Version {
    pub config_version: i64,
    pub released_by: String,
    pub change_ref: String,
    pub note: String,
    pub rates: Rates,
}

/// 料金設定の版の履歴(OCS の初期状態と同じもの)。OCS を呼ばずに、ある時刻に有効だった料金を引く。
pub struct Book {
    pub events: Vec<(i64, String, Version)>,
    pub pos: usize,
}

impl Book {
    pub fn new(rel: &[ReleaseIn]) -> Book {
        let mut events = Vec::new();
        for r in rel {
            let mut unit = HashMap::new();
            for (k, v) in &r.rates {
                unit.insert(k.clone(), (v.unit_size, to_paise(&v.price_per_unit)));
            }
            let at = to_epoch(&r.released_at);
            events.push((at, r.tariff_id.clone(), Version {
                config_version: r.config_version, released_by: r.released_by.clone(), change_ref: r.change_ref.clone(),
                note: r.note.clone(), rates: rates_from(&unit, &r.zero_rated_groups),
            }));
        }
        events.sort_by(|a, b| (a.0, &a.1, a.2.config_version).cmp(&(b.0, &b.1, b.2.config_version)));
        Book { events, pos: 0 }
    }
    pub fn next_after(&self, t: i64) -> Option<i64> {
        self.events[self.pos..].iter().map(|e| e.0).find(|at| *at > t)
    }
}
