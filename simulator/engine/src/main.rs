//! 通信会社の代わり(送り手)。
//!
//!   opsim-engine reference --world world.json --landing data/landing
//!       加入者の台帳と、番号帯・装置の参照表を書く(本番の人数でも1行ずつ)。
//!   opsim-engine history --world world.json --out data/generated [--shards 4] [--inbox …] [--kafka …] [--max-backlog N]
//!       過去の期間を、偽の時計で作る。受け持ちを shards 個に分けて並べて走らせる(装置の写しの数を割り切ること)。
//!   opsim-engine live --world world.json --state DIR --init data/generated --kafka host:9092 --inbox DIR|sftp://… [--landing DIR|sftp://…]
//!       [--peak-rate N | --flat-rate N] …
//!       過去の終わり(--init の live_state.*)か、状態(--state)の続きを、壁時計の「いま」で作り続ける。
//!       [--rebase-csv あるべき残高.csv --rebase-base T の state.bin] で、状態を読んだあとに残高を直す(fn rebase)。
//!   opsim-engine upload --from DIR --to sftp://user@host:port/<置き場> --inbox-key K --known-hosts H
//!   opsim-engine people --world world.json < 番号の一覧
//!   opsim-engine opening --world world.json --out DIR
//!       過去を作らずに始めるときの、加入者ごとの残高(ocs_subscribers.csv)

mod complaints;
mod engine;
mod inject;
mod out;
mod world;

use engine::*;
use out::*;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap};
use std::io::{BufRead, BufWriter, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use world::*;

static STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn on_signal(_: libc::c_int) {
    STOP.store(true, Ordering::SeqCst);
}

fn args() -> (String, HashMap<String, String>) {
    let mut it = std::env::args().skip(1);
    let cmd = it.next().unwrap_or_default();
    let mut m = HashMap::new();
    let rest: Vec<String> = it.collect();
    let mut i = 0;
    while i < rest.len() {
        let k = rest[i].trim_start_matches("--").to_string();
        if i + 1 < rest.len() && !rest[i + 1].starts_with("--") {
            m.insert(k, rest[i + 1].clone());
            i += 2;
        } else {
            m.insert(k, "1".into());
            i += 1;
        }
    }
    (cmd, m)
}

fn main() {
    let (cmd, a) = args();
    match cmd.as_str() {
        "history" => history(&a),
        "live" => live(&a),
        "people" => people(&a),
        "reference" => {
            let w = load_world(Path::new(&a["world"]));
            let pop = Population::new(&w);
            write_reference(&w, &pop, Path::new(&a["landing"]));
        }
        "upload" => upload(&a),
        "opening" => {
            // 過去を作らずに始めるときの、加入者ごとの残高(期間の始まり。live が過去なしで始めるときと同じ)
            let w = load_world(Path::new(&a["world"]));
            let pop = Population::new(&w);
            let mut f = BufWriter::with_capacity(1 << 20, std::fs::File::create(Path::new(&a["out"]).join("ocs_subscribers.csv")).unwrap());
            writeln!(f, "msisdn,balance,tariff_id").unwrap();
            for idx in 0..pop.n {
                let bal = if idx < pop.b { w.opening[idx] } else { pop.opening(idx) };
                writeln!(f, "{},{},{}", pop.msisdn(idx), money(bal), pop.ty(idx).tariff_id).unwrap();
            }
        }
        _ => {
            eprintln!("使い方: opsim-engine history … | live …(src/main.rs の頭)");
            std::process::exit(2);
        }
    }
}

// ---------------------------------------------------------------- 過去づくり

const STEP: f64 = 10.0;
const RELEASE_LAG: i64 = 7200;
const SYNC_S: i64 = 600;

struct ShardOut {
    state: Value,
    arrays: Vec<u8>,
    stats: BTreeMap<String, u64>,
    records: u64,
    skipped: u64,
}

type Settle = BTreeMap<(String, i64), BTreeMap<u8, (i64, i64, Vec<String>)>>;
type Ours = BTreeMap<(String, i64), BTreeMap<u8, (i64, i64)>>;

/// 受け持ちのあいだで分ける精算の控え。足し合わせて、届く時刻が来たものをプロセス 0 が置く。
#[derive(Default)]
struct Shared {
    settle: Settle,
    ours: Ours,
}

fn merge_into(sh: &mut Shared, e: &mut Engine) {
    for (k, rows) in std::mem::take(&mut e.settle) {
        let d = sh.settle.entry(k).or_default();
        for (rg, (c, a, l)) in rows {
            let x = d.entry(rg).or_insert((0, 0, vec![]));
            x.0 += c;
            x.1 += a;
            for v in l {
                if !x.2.contains(&v) {
                    x.2.push(v);
                }
            }
            x.2.sort(); // 受け持ちの来た順によらない
        }
    }
    for (k, rows) in std::mem::take(&mut e.ours) {
        let d = sh.ours.entry(k).or_default();
        for (rg, (c, a)) in rows {
            let x = d.entry(rg).or_insert((0, 0));
            x.0 += c;
            x.1 += a;
        }
    }
}

/// 過去の期間を、偽の時計で作る。受け持ちを shards 個に分けて並べて走らせ、偽の時計の 10 分ごとにそろえる
/// (どの受け持ちも同じ時刻まで作ってから先へ進む。届く順が時刻の順から大きくずれないように)。
///
/// 届け先: --inbox(ディレクトリか sftp://…。既定は --out)と --kafka(無ければ --out のファイル)。受け取る側の
/// 置き場に直接届けるときは --max-backlog で、置き場に溜まったファイルがこの数を下回るまで待つ(受け取る側の速さに合わせる)。
fn history(a: &HashMap<String, String>) {
    let t0 = std::time::Instant::now();
    let world = Arc::new(load_world(Path::new(&a["world"])));
    let out = PathBuf::from(&a["out"]);
    let pop = Arc::new(Population::new(&world));
    let shards: usize = a.get("shards").map(|x| x.parse().unwrap()).unwrap_or(pop.r);
    assert!(pop.r % shards == 0, "--shards は装置の写しの数 {} を割り切ること", pop.r);
    let inbox_at = a.get("inbox").cloned();
    if inbox_at.is_none() {
        for d in ["usage", "settlement"] {
            let _ = std::fs::remove_dir_all(out.join(d));
        }
    }
    let _ = std::fs::remove_dir_all(out.join(".work"));
    std::fs::create_dir_all(out.join(".work")).unwrap();
    let kafka = a.get("kafka").cloned();
    let max_backlog: usize = a.get("max-backlog").map(|x| x.parse().unwrap()).unwrap_or(0);
    let (key, known) = (a.get("inbox-key").cloned(), a.get("known-hosts").cloned());
    let shared = Arc::new(std::sync::Mutex::new(Shared::default()));
    let barrier = Arc::new(std::sync::Barrier::new(shards));
    let seed = world.seed;
    let mut handles = vec![];
    for s in 0..shards {
        let (w, p, o) = (world.clone(), pop.clone(), out.clone());
        let (inbox_at, kafka, key, known) = (inbox_at.clone(), kafka.clone(), key.clone(), known.clone());
        let (shared, barrier) = (shared.clone(), barrier.clone());
        handles.push(std::thread::spawn(move || {
            let t_shard = std::time::Instant::now();
            let mut e = Engine::new(w.clone(), p, s, shards, seed);
            e.release_lag = RELEASE_LAG;
            if shards > 1 {
                e.id_tag = format!("{s:X}");
            }
            e.facts = Some(Facts::new(&o.join(".work").join(format!("facts.{s}.jsonl")), &w.watch));
            let mut inbox: Box<dyn Inbox> = match inbox_at.as_deref() {
                Some(u) if u.starts_with("sftp://") => Box::new(SftpInbox::connect(u, Path::new(key.as_ref().unwrap()), Path::new(known.as_ref().unwrap()))),
                Some(d) => Box::new(LocalInbox::new(Path::new(d))),
                None => Box::new(LocalInbox::new(&o)),
            };
            let mut dataset = None;
            let mut msgs: Box<dyn Messages> = match kafka.as_deref() {
                Some(b) => Box::new(KafkaMessages::new(b)),
                None => {
                    dataset = Some(o.join(".work"));
                    Box::new(DatasetMessages::new(&o.join(".work"), s))
                }
            };
            e.gen_until = Some(w.win_start as f64);
            let mut t = w.win_start as f64;
            let end = w.win_end as f64;
            while t < end {
                t = (t + STEP).min(end);
                e.step(t, inbox.as_mut(), msgs.as_mut());
                if (t as i64) % SYNC_S == 0 || t >= end {
                    merge_into(&mut shared.lock().unwrap(), &mut e);
                    barrier.wait();
                    if s == 0 {
                        // 届く時刻が来た精算を置き、受け取る側に溜まりすぎていれば待つ
                        {
                            let mut sh = shared.lock().unwrap();
                            let due: Vec<(String, i64)> = sh.settle.keys().filter(|k| k.1 + SETTLEMENT_DELAY_S <= t as i64).cloned().collect();
                            for k in due {
                                let rows = sh.settle.remove(&k).unwrap();
                                e.settle.insert(k.clone(), rows);
                                if let Some(o) = sh.ours.remove(&k) {
                                    e.ours.insert(k, o);
                                }
                            }
                        }
                        e.settlement(t as i64, inbox.as_mut(), msgs.as_mut());
                        while max_backlog > 0 && inbox.backlog() > max_backlog {
                            std::thread::sleep(std::time::Duration::from_secs(2));
                        }
                    }
                    barrier.wait();
                }
            }
            e.drain(inbox.as_mut(), msgs.as_mut());
            merge_into(&mut shared.lock().unwrap(), &mut e);
            msgs.close();
            e.facts.as_mut().unwrap().close();
            let mut stats: BTreeMap<String, u64> = e.stats.iter().map(|(k, v)| (k.to_string(), *v)).collect();
            stats.insert("recharges".into(), e.stats.get("op.recharge").copied().unwrap_or(0));
            stats.insert("log_lines".into(), e.stats.get("op.log").copied().unwrap_or(0));
            stats.insert("shard_ms".into(), t_shard.elapsed().as_millis() as u64);
            let _ = dataset;
            ShardOut { state: e.state(), arrays: e.arrays_bytes(), stats, records: e.records, skipped: e.skipped }
        }));
    }
    let parts: Vec<ShardOut> = handles.into_iter().map(|h| h.join().expect("受け持ちの1つが落ちた")).collect();
    let t_gen = t0.elapsed().as_secs_f64();
    let sh = std::mem::take(&mut *shared.lock().unwrap());
    let (settle, ours) = (sh.settle, sh.ours);
    let mut stats: BTreeMap<String, u64> = BTreeMap::new();
    for p in &parts {
        for (k, v) in &p.stats {
            *stats.entry(k.clone()).or_insert(0) += v;
        }
    }
    let (stl_files, stl_lines) = (stats.get("settlement_files").copied().unwrap_or(0), stats.get("settlement_lines").copied().unwrap_or(0));

    // チャージとログを、時刻の順に1本にまとめる
    let (n_rch, n_log) = if kafka.is_none() {
        (merge_sorted(&out.join(".work"), "recharges", shards, &out.join("recharges.jsonl")),
         merge_sorted(&out.join(".work"), "logs", shards, &out.join("logs.txt")))
    } else {
        (stats.get("recharges").copied().unwrap_or(0), stats.get("log_lines").copied().unwrap_or(0))
    };

    // 続きの状態(生きた送り手は 1 つで全部を受け持つ)
    let mut st = parts[0].state.clone();
    let mut merge_map = |k: &str| {
        let mut m = Map::new();
        for p in &parts {
            for (x, v) in p.state[k].as_object().unwrap() {
                m.insert(x.clone(), v.clone());
            }
        }
        st[k] = Value::Object(m);
    };
    merge_map("seq");
    merge_map("counter");
    merge_map("last_created");
    let enc_settle: Map<String, Value> = settle.iter().map(|((p, d), rows)| (format!("{p}|{d}"), json!(rows.iter().map(|(rg, (c, a, l))| (RGS[*rg as usize].to_string(), json!([c, a, l]))).collect::<Map<_, _>>()))).collect();
    let enc_ours: Map<String, Value> = ours.iter().map(|((p, d), rows)| (format!("{p}|{d}"), json!(rows.iter().map(|(rg, (c, a))| (RGS[*rg as usize].to_string(), json!([c, a]))).collect::<Map<_, _>>()))).collect();
    st["settle"] = Value::Object(enc_settle);
    st["ours"] = Value::Object(enc_ours);
    st["shard"] = json!(0);
    st["shards"] = json!(1);
    st["log_no"] = json!(parts.iter().map(|p| p.state["log_no"].as_u64().unwrap()).sum::<u64>());
    if shards > 1 {
        st["id_tag"] = json!("L");
        st["recharge_no"] = json!(0);
        st["carry"] = json!({});
    }
    // 障害の数は全員分を足す
    if let Some(injs) = st["injections"].as_array_mut() {
        for inj in injs.iter_mut() {
            let mut counts: BTreeMap<String, i64> = BTreeMap::new();
            for p in &parts {
                for o in p.state["injections"].as_array().unwrap() {
                    if o["id"] == inj["id"] {
                        for (k, v) in o["counts"].as_object().unwrap() {
                            *counts.entry(k.clone()).or_insert(0) += v.as_i64().unwrap_or(0);
                        }
                    }
                }
            }
            inj["counts"] = json!(counts);
        }
    }
    let size = local_size(&pop, 1);
    let mut bal = vec![0i64; size];
    let mut last = vec![0i64; size];
    for (s, p) in parts.iter().enumerate() {
        let n = p.arrays.len() / 16;
        for li in 0..n {
            let idx = ((li / pop.b) * shards + s) * pop.b + li % pop.b;
            if idx < size {
                bal[idx] = i64::from_le_bytes(p.arrays[li * 8..li * 8 + 8].try_into().unwrap());
                last[idx] = i64::from_le_bytes(p.arrays[(n + li) * 8..(n + li) * 8 + 8].try_into().unwrap());
            }
        }
    }
    let mut raw = Vec::with_capacity(size * 16);
    bal.iter().chain(last.iter()).for_each(|v| raw.extend_from_slice(&v.to_le_bytes()));
    std::fs::write(out.join("live_state.bin"), &raw).unwrap();
    std::fs::write(out.join("live_state.json"), st.to_string() + "\n").unwrap();
    // OCS の代役の残高(期間の終わり)
    {
        let mut f = BufWriter::with_capacity(1 << 20, std::fs::File::create(out.join("ocs_subscribers.csv")).unwrap());
        writeln!(f, "msisdn,balance,tariff_id").unwrap();
        for idx in 0..pop.n {
            writeln!(f, "{},{},{}", pop.msisdn(idx), money(bal[idx]), pop.ty(idx).tariff_id).unwrap();
        }
    }
    let records: u64 = parts.iter().map(|p| p.records).sum();
    let skipped: u64 = parts.iter().map(|p| p.skipped).sum();
    let summary = json!({
        "usage_records": stats.get("usage_records").copied().unwrap_or(0),
        "usage_files": stats.get("usage_files").copied().unwrap_or(0),
        "usage_files_csv": stats.get("usage_files_csv").copied().unwrap_or(0),
        "usage_files_fw": stats.get("usage_files_fw").copied().unwrap_or(0),
        "usage_files_resent": stats.get("usage_files_resent").copied().unwrap_or(0),
        "usage_bad_lines": stats.get("usage_bad_lines").copied().unwrap_or(0),
        "recharges": n_rch, "log_lines": n_log, "settlement_files": stl_files, "settlement_lines": stl_lines,
        "records_made": records, "skipped": skipped, "subscribers": pop.n, "replicas": pop.r, "shards": shards,
        "clock_skew_s": element_replicas(&world, pop.r).iter().filter(|e| clock_skew(e) != 0)
            .map(|e| (e.label.clone(), json!(clock_skew(e)))).collect::<Map<String, Value>>(),
        "seconds": t0.elapsed().as_secs_f64(), "until_shards_done_seconds": t_gen,
        "shard_seconds": parts.iter().map(|p| p.stats.get("shard_ms").copied().unwrap_or(0) as f64 / 1000.0).collect::<Vec<_>>(),
    });
    std::fs::write(out.join(".work").join("summary.json"), summary.to_string()).unwrap();
    println!("{summary}");
}

/// 加入者の台帳(landing/subscribers.csv)、番号帯と装置の参照表(landing/ref/)。本番の人数でも1行ずつ書く。
fn write_reference(w: &WorldIn, pop: &Population, landing: &Path) {
    std::fs::create_dir_all(landing.join("ref")).unwrap();
    let city: HashMap<String, String> = w.circles.iter().map(|c| (c.code.clone(), c.city.clone())).collect();
    let mut f = BufWriter::with_capacity(1 << 20, std::fs::File::create(landing.join("subscribers.csv")).unwrap());
    writeln!(f, "msisdn,imsi,imei,account_no,name,address,id_doc_no,circle,tariff_id,activation_date,status,email,segment,preferred_channel,source_ref").unwrap();
    for idx in 0..pop.n {
        writeln!(f, "{}", pop.ledger_row(idx, w, &city)).unwrap();
    }
    f.flush().unwrap();
    let mut s = String::from("prefix4,circle\n");
    for (p, c) in pop.number_series(w) {
        s.push_str(&format!("{p},{c}\n"));
    }
    std::fs::write(landing.join("ref").join("number_series.csv"), s).unwrap();
    let mut s = String::from("ne_host,ip,kind,format,circles\n");
    for e in element_replicas(w, pop.r) {
        let f = match e.fmt { Fmt::Csv => "csv", Fmt::Fw => "fw", Fmt::None => "" };
        s.push_str(&format!("{},{},{},{},{}\n", e.host, e.ip, e.kind, f, e.circles.join("|")));
    }
    std::fs::write(landing.join("ref").join("network_elements.csv"), s).unwrap();
}

/// 受け持ちごとの「時刻 \t 行」のファイルを、時刻の順(同じ時刻は受け持ちの順)に1本にまとめる。
fn merge_sorted(dir: &Path, name: &str, shards: usize, dest: &Path) -> u64 {
    let mut readers: Vec<std::io::Lines<std::io::BufReader<std::fs::File>>> = (0..shards)
        .map(|s| std::io::BufReader::with_capacity(1 << 20, std::fs::File::open(dir.join(format!("{name}.{s}.tsv"))).unwrap()).lines())
        .collect();
    let mut heads: Vec<Option<(i64, String)>> = readers.iter_mut().map(next_line).collect();
    let mut w = BufWriter::with_capacity(1 << 20, std::fs::File::create(dest).unwrap());
    let mut n = 0;
    loop {
        let best = heads.iter().enumerate().filter_map(|(i, h)| h.as_ref().map(|(t, _)| (*t, i))).min();
        let Some((_, i)) = best else { break };
        let (_, line) = heads[i].take().unwrap();
        w.write_all(line.as_bytes()).unwrap();
        w.write_all(b"\n").unwrap();
        n += 1;
        heads[i] = next_line(&mut readers[i]);
    }
    w.flush().unwrap();
    for s in 0..shards {
        let _ = std::fs::remove_file(dir.join(format!("{name}.{s}.tsv")));
    }
    n
}

fn next_line(r: &mut std::io::Lines<std::io::BufReader<std::fs::File>>) -> Option<(i64, String)> {
    r.next().map(|l| {
        let l = l.unwrap();
        let (t, v) = l.split_once('\t').unwrap();
        (t.parse().unwrap(), v.to_string())
    })
}

/// ディレクトリの中身を、受け取る側の SFTP に同じ相対パスで置く(台帳、タリフの文書、苦情、OCS の初期状態など)。
/// 置き方は利用ファイルと同じ(隠した名前で書いてから付け替える)。ファイルの時刻は置いた時刻。
fn upload(a: &HashMap<String, String>) {
    let from = PathBuf::from(&a["from"]);
    let to = &a["to"]; // sftp://user@host:port/<置き場>
    let (base, top) = to.rsplit_once('/').unwrap();
    let mut sftp = SftpInbox::connect(&format!("{base}/"), Path::new(&a["inbox-key"]), Path::new(&a["known-hosts"]));
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs() as i64;
    let mut n = 0;
    let mut stack = vec![from.clone()];
    while let Some(d) = stack.pop() {
        for e in std::fs::read_dir(&d).unwrap().flatten() {
            let p = e.path();
            if p.is_dir() {
                stack.push(p);
                continue;
            }
            let rel = p.parent().unwrap().strip_prefix(&from).unwrap().to_string_lossy().to_string();
            let sub = if rel.is_empty() { String::new() } else { rel };
            sftp.put_stream(top, &sub, &p, now);
            n += 1;
        }
    }
    println!("{}", json!({"uploaded": n, "to": to}));
}

/// 加入者の台帳の行(標準入力の番号ごとに1行)。写しの氏名などの作り方を1か所(ここ)にするため、苦情づくりが使う。
fn people(a: &HashMap<String, String>) {
    let world = load_world(Path::new(&a["world"]));
    let pop = Population::new(&world);
    let city: HashMap<String, String> = world.circles.iter().map(|c| (c.code.clone(), c.city.clone())).collect();
    let mut out = BufWriter::new(std::io::stdout());
    for line in std::io::stdin().lock().lines() {
        let idx: usize = line.unwrap().trim().parse().unwrap();
        writeln!(out, "{}", pop.ledger_row(idx, &world, &city)).unwrap();
    }
}

// ---------------------------------------------------------------- 生きた送り手

fn live(a: &HashMap<String, String>) {
    let world = Arc::new(load_world(Path::new(&a["world"])));
    let pop = Arc::new(Population::new(&world));
    let state_dir = PathBuf::from(&a["state"]);
    std::fs::create_dir_all(&state_dir).unwrap();
    let seed = a.get("seed").map(|x| x.parse().unwrap()).unwrap_or_else(|| std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos() as u64);
    let mut e = Engine::new(world.clone(), pop.clone(), 0, 1, seed);
    e.keep_recent = true;   // 人が後から読み直しを注入できる(opsim.inject)
    if let Some(r) = a.get("peak-rate") {
        e.peak_rate = r.parse().unwrap();
    }
    // --flat-rate N: 1日の波を使わず、いつも毎秒 N 件(負荷試験で、山の速さを何時間も保つとき)
    if let Some(r) = a.get("flat-rate") {
        e.peak_rate = r.parse().unwrap();
        e.flat = true;
    }
    e.ocs = a.get("ocs").cloned();
    // 続き: 自分の状態があればそれ、無ければ過去の終わり。過去を作っていなければ(負荷試験で世界だけ作ったとき)、
    // いまから、期間の始まりの残高で始める
    let past = if state_dir.join("state.json").exists() {
        Some((state_dir.join("state.json"), state_dir.join("state.bin")))
    } else {
        a.get("init").map(|d| (PathBuf::from(d).join("live_state.json"), PathBuf::from(d).join("live_state.bin"))).filter(|(j, _)| j.exists())
    };
    match past {
        Some((sj, sb)) => {
            let st: Value = serde_json::from_slice(&std::fs::read(&sj).unwrap()).unwrap();
            e.load_state(&st);
            e.load_arrays(&std::fs::read(&sb).unwrap());
            if let (Some(csv), Some(base)) = (a.get("rebase-csv"), a.get("rebase-base")) {
                // 1度だけ。直したら状態を書き、印を置く(引数を付けたまま起き直しても、同じ直しを重ねない)
                let mark = state_dir.join("rebase.applied");
                let key = format!("{csv} {}", std::fs::metadata(csv).map(|m| m.len()).unwrap_or(0));
                if std::fs::read_to_string(&mark).map(|x| x.trim() == key).unwrap_or(false) {
                    eprintln!("{}", json!({"rebase": csv, "skipped": "直し済み"}));
                } else {
                    rebase(&mut e, Path::new(csv), Path::new(base));
                    save(&e, &state_dir);
                    inject::atomic_write(&mark, key.as_bytes());
                }
            }
        }
        None => {
            eprintln!("過去の終わりの状態が無いので、いまから始める(期間の始まりの残高、過去の障害の段取りは使わない)");
            e.start_fresh();
        }
    }

    let mut inbox: Box<dyn Inbox> = match a.get("inbox").map(String::as_str) {
        Some(u) if u.starts_with("sftp://") => Box::new(SftpInbox::connect(u, Path::new(&a["inbox-key"]), Path::new(&a["known-hosts"]))),
        Some(d) => Box::new(LocalInbox::new(Path::new(d))),
        None => panic!("--inbox が要る"),
    };
    // 苦情の置き場(受ける側の landing/。SFTP なら sftp://…/landing)。渡したときだけ、苦情を出す
    let mut landing: Option<Box<dyn Inbox>> = a.get("landing").map(|u| -> Box<dyn Inbox> {
        if u.starts_with("sftp://") {
            Box::new(SftpInbox::connect(u, Path::new(&a["inbox-key"]), Path::new(&a["known-hosts"])))
        } else {
            Box::new(LocalInbox::new(Path::new(u)))
        }
    });
    e.complaints_on = landing.is_some();
    let mut msgs: Box<dyn Messages> = match (a.get("kafka"), a.get("dry-run")) {
        (_, Some(f)) => Box::new(JsonlMessages::new(Path::new(f))),
        (Some(b), _) => Box::new(KafkaMessages::new(b)),
        _ => panic!("--kafka か --dry-run が要る"),
    };
    unsafe {
        libc::signal(libc::SIGTERM, on_signal as *const () as usize);
        libc::signal(libc::SIGINT, on_signal as *const () as usize);
    }
    let duration: f64 = a.get("duration").map(|x| x.parse().unwrap()).unwrap_or(0.0);
    let report_every: f64 = a.get("report-every").map(|x| x.parse().unwrap()).unwrap_or(10.0);
    let wall = || std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
    // 時計: 既定は壁時計。--clock-start と --speed で、決めた時刻から速めて回せる(試験用)
    let w0 = wall();
    let c0: f64 = a.get("clock-start").map(|x| x.parse().unwrap()).unwrap_or(w0);
    let speed: f64 = a.get("speed").map(|x| x.parse().unwrap()).unwrap_or(1.0);
    let now_f = || c0 + (wall() - w0) * speed;
    let t_start = now_f();
    let (mut last_report, mut last_records, mut last_msgs) = (t_start, 0u64, 0u64);
    let (mut last_state, mut last_ctl, mut last_ocs) = (0.0, 0.0, 0.0);
    // 操作ページが毎秒読む: 流れの様子(直近数秒の実際の毎秒の件数)と、障害の状態(被害の数)
    let mut last_flow_at = 0.0;
    let mut flow_window: std::collections::VecDeque<(f64, u64)> = std::collections::VecDeque::new();
    let mut last_status = String::new();
    let mut saver: Option<std::thread::JoinHandle<()>> = None;
    let mut ctl_mtime: i128 = 0;
    loop {
        if STOP.load(Ordering::SeqCst) {
            break;
        }
        let now = now_f();
        if duration > 0.0 && (now - t_start) / speed >= duration {
            break;
        }
        if now - last_ctl >= 1.0 {
            last_ctl = now;
            e.read_control(&state_dir, now as i64, &mut ctl_mtime, msgs.as_mut());
        }
        if e.ocs.is_some() && now - last_ocs >= 10.0 {
            last_ocs = now;
            e.refresh_rates(now as i64, msgs.as_mut());
        }
        let behind = e.gen_until.map(|g| g < now - 60.0).unwrap_or(false);
        if behind {
            // 状態の時刻(過去の終わり、止まっていた間)から「いま」まで、待たずに埋める。届いた時刻は本来の時刻
            let g = e.gen_until.unwrap();
            e.step((g + 60.0).min(now), inbox.as_mut(), msgs.as_mut());
        } else {
            e.step(now, inbox.as_mut(), msgs.as_mut());
        }
        e.settlement(e.now, inbox.as_mut(), msgs.as_mut());
        if let Some(l) = landing.as_mut() {
            e.deliver_complaints(e.now, l.as_mut(), msgs.as_mut());
        }
        if now - last_flow_at >= 1.0 {
            last_flow_at = now;
            // 実際の毎秒の件数は直近 3 秒で数える(1 秒だと刻みの揺れが出る。長いと流量を変えたときの追従が遅れる)
            flow_window.push_back((now, e.records));
            while flow_window.len() > 4 {
                flow_window.pop_front();
            }
            let (t0, r0) = flow_window[0];
            let rps = if now > t0 { (e.records - r0) as f64 / (now - t0) } else { 0.0 };
            let flow = json!({"at": ts(now as i64), "peak_rate": e.peak_rate * e.shards as f64, "flat": e.flat, "level": e.level(now as i64),
                              "records_per_s": (rps * 10.0).round() / 10.0, "behind_s": (now - e.gen_until.unwrap_or(now)).round()});
            inject::atomic_write(&state_dir.join("flow.json"), flow.to_string().as_bytes());
            let st = e.status_json();
            if st != last_status {
                inject::atomic_write(&state_dir.join("status.json"), st.as_bytes());
                last_status = st;
            }
        }
        // 状態(5,000 万人の残高で 800MB ほど)は写しを取って裏で書く。書いている間も作り続ける(前の書き込みが
        // 終わっていなければ、次の回に回す)
        if now - last_state >= 10.0 && saver.as_ref().map(|h| h.is_finished()).unwrap_or(true) {
            last_state = now;
            if let Some(h) = saver.take() {
                h.join().unwrap();
            }
            let (bin, st, dir) = (e.arrays_bytes(), e.state().to_string(), state_dir.clone());
            saver = Some(std::thread::spawn(move || {
                inject::atomic_write(&dir.join("state.bin"), &bin);
                inject::atomic_write(&dir.join("state.json"), st.as_bytes());
            }));
        }
        if now - last_report >= report_every {
            let m: u64 = ["op.recharge", "op.log"].iter().map(|k| e.stats.get(k).copied().unwrap_or(0)).sum();
            let dt = now - last_report;
            println!("{}", json!({
                "at": ts(now as i64), "records_per_s": ((e.records - last_records) as f64 / dt * 10.0).round() / 10.0,
                "messages_per_s": ((m - last_msgs) as f64 / dt * 10.0).round() / 10.0, "level": e.level(now as i64),
                "behind_s": (now - e.gen_until.unwrap_or(now)).round(), "skipped": e.skipped, "errors": msgs.errors(),
                "sent": e.stats, "active": e.injections.iter().filter(|i| i.status == "active").map(|i| i.id.clone()).collect::<Vec<_>>(),
            }));
            let _ = std::io::stdout().flush();
            last_report = now;
            last_records = e.records;
            last_msgs = m;
        }
        if !behind {
            std::thread::sleep(std::time::Duration::from_millis(if speed > 1.0 { 20 } else { 250 }));
        }
    }
    // 止める時は、開いているファイルを閉じて置き、待っているものを全部送ってから止まる
    e.drain(inbox.as_mut(), msgs.as_mut());
    if let Some(h) = saver.take() {
        h.join().unwrap();
    }
    save(&e, &state_dir);
    msgs.close();
    println!("{}", json!({"stopped": ts(e.now), "records": e.records, "sent": e.stats, "errors": msgs.errors()}));
}

fn save(e: &Engine, dir: &Path) {
    inject::atomic_write(&dir.join("state.bin"), &e.arrays_bytes());
    inject::atomic_write(&dir.join("state.json"), e.state().to_string().as_bytes());
    e.write_status(dir);
}

/// 残高を外から直す(状態を失ったあとの立て直し)。CSV(msisdn,balance。ルピー)は時刻 T の「あるべき残高」、
/// base は T の時点の state.bin の写し。T のあとに使った分を保つため、「CSV の値 +(いまの残高 − T の残高)」を入れる
fn rebase(e: &mut Engine, csv: &Path, base: &Path) {
    let raw = std::fs::read(base).unwrap();
    let mut want: HashMap<String, i64> = HashMap::new();
    for (i, line) in std::fs::read_to_string(csv).unwrap().lines().enumerate() {
        let mut f = line.trim().split(',');
        let (Some(m), Some(b)) = (f.next(), f.next()) else { continue };
        let Ok(rupees) = b.trim().parse::<f64>() else {
            assert!(i == 0, "{csv:?} の {} 行目の残高が読めない: {line}", i + 1);
            continue;   // 見出し
        };
        want.insert(m.trim().to_string(), (rupees * 100.0).round() as i64);
    }
    let rows = want.len();
    let n = e.bal.len();
    assert!(raw.len() >= n * 8, "T の写し {base:?} が途中まで({} バイト)", raw.len());
    let (mut set, mut moved) = (0usize, 0i64);
    for li in 0..n {
        let idx = e.idx_of(li);
        if let Some(v) = want.remove(&e.pop.msisdn(idx)) {
            let at_t = i64::from_le_bytes(raw[li * 8..li * 8 + 8].try_into().unwrap());
            let nb = v + (e.bal[li] - at_t);
            moved += (nb - e.bal[li]).abs();
            e.bal[li] = nb;
            set += 1;
        }
    }
    eprintln!("{}", json!({"rebase": csv.display().to_string(), "rows": rows, "set": set, "unknown_msisdn": want.len(),
                           "moved_rupees": moved as f64 / 100.0}));
}
