//! 障害(起こす・止める・選ぶ)、障害の指示のファイル、OCS の代役、状態の保存と読み込み。

use crate::engine::*;
use crate::out::Messages;
use crate::world::*;
use rand::rngs::SmallRng;
use rand::{Rng, SeedableRng};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::Path;

pub const CONTROL_FILE: &str = "injections.json";

fn seed_of(s: &str) -> u64 {
    // 障害の ID から決まる乱数(同じ ID なら同じものを選ぶ)
    let mut h: u64 = 0xcbf29ce484222325;
    for b in s.bytes() {
        h ^= b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    h
}

fn to_strs(v: Option<&Value>) -> Vec<String> {
    v.and_then(|x| x.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(|s| s.split('.').next().unwrap().to_string())).collect()).unwrap_or_default()
}

impl Engine {
    pub fn start(&mut self, item: &Value, t: i64, msgs: &mut dyn Messages) -> usize {
        let id = item["id"].as_str().unwrap().to_string();
        let mut inj = Inj {
            id: id.clone(), kind: item["kind"].as_str().unwrap().to_string(),
            params: item.get("params").and_then(|p| p.as_object()).cloned().unwrap_or_default(),
            started_at: t, until: None, targets: Map::new(), counts: BTreeMap::new(), status: "active".into(), error: String::new(),
            label: 0,
        };
        if let Some(u) = item.get("until").and_then(|v| v.as_i64()) {
            inj.until = Some(u);
        } else if let Some(m) = item.get("minutes").and_then(|v| v.as_f64()) {
            inj.until = Some(t + (m * 60.0) as i64);
        }
        inj.label = self.label_of(&id);
        self.injections.push(inj);
        let i = self.injections.len() - 1;
        self.inj_ix.insert(id.clone(), i);
        if let Err(e) = self.resolve(i, t) {
            self.injections[i].status = "failed".into();
            self.injections[i].error = e;
            return i;
        }
        self.reindex();
        if self.leader {
            let inj = &self.injections[i];
            let mut targets = inj.targets.clone();
            targets.remove("subscriber_idx"); // 加入者の番号は書かない
            let v = json!({"injection_id": inj.id, "event": "start", "kind": inj.kind, "at": ts(t), "params": inj.params, "targets": targets});
            self.label_msg(msgs, t, &id, v);
        }
        i
    }

    pub fn stop(&mut self, i: usize, t: i64, rolled_back: bool, msgs: &mut dyn Messages) {
        if self.injections[i].kind == "tariff" && !rolled_back && self.leader {
            if let Some(ocs) = self.ocs.clone() {
                let tid = self.injections[i].targets["tariff_id"].as_str().unwrap().to_string();
                let good = self.injections[i].targets["good_version"].as_i64().unwrap();
                if let Ok(cfg) = ocs_get(&ocs, &tid) {
                    if cfg["active_version"].as_i64() != Some(good) {
                        let _ = ureq::post(&format!("{ocs}/tariff-config/{tid}/rollback")).send_json(json!({"to_version": good}));
                        self.refresh_rates(t, msgs);
                    }
                }
            }
        }
        let inj = &mut self.injections[i];
        inj.status = "stopped".into();
        inj.targets.insert("stopped_at".into(), json!(ts(t)));
        self.reindex();
        if self.injections[i].kind == "stall" {
            let labs = self.injections[i].targets.get("elements").cloned();
            let labs = to_strs(labs.as_ref());
            let held: usize = self.outq.iter().filter(|(ne, _)| labs.contains(&self.els[**ne].label)).map(|(_, q)| q.len()).sum();
            self.injections[i].add("files_held", held as i64);
            let nes: Vec<usize> = self.outq.keys().copied().filter(|ne| labs.contains(&self.els[*ne].label)).collect();
            for ne in nes {
                self.unstalled.insert(ne, t);
            }
        }
        if self.leader {
            let inj = &self.injections[i];
            let mut counts = Map::new();
            for (k, v) in &inj.counts {
                if let Some(base) = k.strip_suffix("_paise") {
                    counts.insert(base.to_string(), json!(*v as f64 / 100.0));
                } else {
                    counts.insert(k.clone(), json!(v));
                }
            }
            let v = json!({"injection_id": inj.id, "event": "stop", "kind": inj.kind, "at": ts(t), "counts": counts,
                           "rolled_back_by_system": rolled_back});
            let id = inj.id.clone();
            self.label_msg(msgs, t, &id, v);
        }
    }

    /// 既定値を埋め、起こす。
    fn resolve(&mut self, i: usize, t: i64) -> Result<(), String> {
        let id = self.injections[i].id.clone();
        let kind = self.injections[i].kind.clone();
        let mut p = self.injections[i].params.clone();
        let mut rng = SmallRng::seed_from_u64(seed_of(&id));
        let mediation: Vec<usize> = (0..self.els.len()).filter(|e| self.els[*e].fmt != Fmt::None).collect();
        let gws: Vec<usize> = (0..self.els.len()).filter(|e| self.els[*e].kind == "data-gateway" && self.els[*e].replica == 0).collect();
        let mut busy: Vec<String> = vec![];
        for (j, o) in self.injections.iter().enumerate() {
            if j != i && o.status == "active" {
                if let Some(e) = o.targets.get("element").and_then(|v| v.as_str()) {
                    busy.push(e.to_string());
                }
                busy.extend(to_strs(o.targets.get("elements")));
            }
        }
        let pick_element = |rng: &mut SmallRng, p: &Map<String, Value>, pool: &[usize], els: &[Ne], by_label: &HashMap<String, usize>| -> Result<String, String> {
            if let Some(name) = p.get("element").and_then(|v| v.as_str()) {
                let lab = name.split('.').next().unwrap().to_string();
                if lab == "all" {
                    return Ok(lab);
                }
                if !by_label.contains_key(&lab) {
                    return Err(format!("装置 {name} がない"));
                }
                return Ok(lab);
            }
            let free: Vec<usize> = pool.iter().copied().filter(|e| !busy.contains(&els[*e].label)).collect();
            let pool = if free.is_empty() { pool.to_vec() } else { free };
            Ok(els[pool[rng.gen_range(0..pool.len())]].label.clone())
        };
        let mut targets = Map::new();
        match kind.as_str() {
            "tariff" => {
                let ocs = self.ocs.clone().ok_or("料金の誤りには OCS の代役が要る(--ocs)")?;
                let rg = p.entry("rating_group").or_insert(json!("roam-data")).as_str().unwrap().to_string();
                let factor = p.entry("factor").or_insert(json!(3.0)).as_f64().unwrap_or(3.0);
                let tid = match p.get("tariff").and_then(|v| v.as_str()) {
                    Some(x) => x.to_string(),
                    None => {
                        let mut counts: BTreeMap<String, usize> = BTreeMap::new();
                        for s in &self.w.types {
                            let ti = self.tariff_ix[&s.tariff_id] as usize;
                            if s.status == "active" && self.rates[ti] == self.doc_rates[ti] {
                                *counts.entry(s.tariff_id.clone()).or_insert(0) += 1;
                            }
                        }
                        counts.iter().max_by(|a, b| a.1.cmp(b.1).then(b.0.cmp(a.0))).map(|x| x.0.clone()).ok_or("タリフが無い")?
                    }
                };
                let ti = *self.tariff_ix.get(&tid).ok_or(format!("タリフ {tid} がない"))? as usize;
                let rgi = rg_of(&rg) as usize;
                let cfg = ocs_get(&ocs, &tid)?;
                let (doc_unit, doc_price) = self.doc_rates[ti].unit[rgi];
                let now_rate = cfg["rates"].as_array().unwrap().iter().find(|r| r["rating_group"] == rg.as_str())
                    .map(|r| (r["unit_size"].as_i64().unwrap(), to_paise(&r["price_per_unit"]))).unwrap();
                if now_rate != (doc_unit, doc_price) {
                    return Err(format!("{tid} の {rg} はすでにタリフ文書と違う。先に巻き戻すか、別のタリフを選ぶ"));
                }
                let bad = (doc_price as f64 * factor).round() as i64;
                let who = format!("u_relops_{:02}", rng.gen_range(1..=9));
                let note = if rg.starts_with("roam") { "roaming zone table refresh" } else { "rate card refresh" };
                let cr = format!("CR-{}", rng.gen_range(10000..=99999));
                let rel: Value = ureq::post(&format!("{ocs}/tariff-config/{tid}/release"))
                    .send_json(json!({"rates": {rg.clone(): {"unit_size": doc_unit, "price_per_unit": bad as f64 / 100.0}},
                                      "released_by": who, "note": note, "change_ref": cr}))
                    .map_err(|e| format!("OCS に出せない: {e}"))?.into_json().map_err(|e| e.to_string())?;
                p.insert("tariff".into(), json!(tid));
                targets.insert("tariff_id".into(), json!(tid));
                targets.insert("good_version".into(), cfg["active_version"].clone());
                targets.insert("bad_version".into(), rel["active_version"].clone());
                targets.insert("documented_price".into(), json!(doc_price as f64 / 100.0));
                targets.insert("charged_price".into(), json!(bad as f64 / 100.0));
                let l = self.injections[i].label;
                self.tariff_label.insert(ti as u16, l);
            }
            "drop" => {
                let fraud_circles: Vec<String> = vec![];
                let pool: Vec<usize> = gws.iter().copied().filter(|e| self.els[*e].circles.len() == 4 && !self.els[*e].circles.iter().any(|c| fraud_circles.contains(c))).collect();
                let pool = if pool.is_empty() { gws.clone() } else { pool };
                let lab = pick_element(&mut rng, &p, &pool, &self.els, &self.by_label)?;
                p.entry("fraction").or_insert(json!(0.9));
                p.entry("lost_files").or_insert(json!(0.1));
                let st = p.entry("stage").or_insert(json!("both")).as_str().unwrap_or("").to_string();
                if !["both", "mediation", "transit"].contains(&st.as_str()) {
                    return Err("stage は both | mediation | transit".into());
                }
                targets.insert("element".into(), json!(lab));
            }
            "duplicate" => {
                let mut labs = to_strs(p.get("elements"));
                if labs.is_empty() {
                    if let Some(e) = p.get("element").and_then(|v| v.as_str()) {
                        labs.push(e.split('.').next().unwrap().to_string());
                    }
                }
                if labs.is_empty() {
                    let voice: Vec<usize> = (0..self.els.len()).filter(|e| self.els[*e].kind == "voice-mediation" && self.els[*e].replica == 0).collect();
                    let v = voice[rng.gen_range(0..voice.len())];
                    let free: Vec<usize> = gws.iter().copied().filter(|e| !busy.contains(&self.els[*e].label)).collect();
                    let pool = if free.is_empty() { gws.clone() } else { free };
                    let g = pool[rng.gen_range(0..pool.len())];
                    labs = vec![self.els[v].label.clone(), self.els[g].label.clone()];
                }
                for l in &labs {
                    if !self.by_label.contains_key(l) {
                        return Err(format!("装置 {l} がない"));
                    }
                }
                targets.insert("elements".into(), json!(labs));
                if p.get("windows").is_none() {
                    p.entry("lookback_minutes").or_insert(json!(60));
                }
            }
            "partner-gap" => {
                let pid = match p.get("partner").and_then(|v| v.as_str()) {
                    Some(x) => x.to_string(),
                    None => self.w.partners.iter().max_by(|a, b| a.weight.partial_cmp(&b.weight).unwrap()).unwrap().partner_id.clone(),
                };
                if !self.w.partners.iter().any(|x| x.partner_id == pid) {
                    return Err(format!("相手先 {pid} がない"));
                }
                p.insert("partner".into(), json!(pid));
                p.entry("missing").or_insert(json!(0.15));
                p.entry("unrated").or_insert(json!(true));
                targets.insert("partner_id".into(), json!(pid));
                if p["unrated"].as_bool().unwrap_or(false) {
                    if self.leader {
                        let roam = self.roam[0];
                        self.log(t, roam, "ERROR", "mediation", "PARTNER_SYNC", &[("partner", pid.clone()), ("status", "FAILED".into())],
                                 "partner rate sheet sync failed: certificate rejected by peer");
                    }
                    self.next_sync.insert(pid, t + PARTNER_SYNC_FAILED_S);
                }
            }
            "fraud" => {
                let cluster = p.entry("cluster").or_insert(json!("C-118")).as_str().unwrap().to_string();
                if !self.w.cluster_cells.contains_key(&cluster) {
                    return Err(format!("クラスタ {cluster} がない"));
                }
                let n = p.entry("lines").or_insert(json!(8)).as_u64().unwrap_or(8) as usize;
                p.entry("per_hour").or_insert(json!(12.0));
                let taken: Vec<u64> = self.injections.iter().enumerate().filter(|(j, o)| *j != i && o.kind == "fraud")
                    .flat_map(|(_, o)| o.targets.get("subscriber_idx").and_then(|v| v.as_array()).cloned().unwrap_or_default())
                    .filter_map(|v| v.as_u64()).collect();
                let zero = |s: &TypeSub| self.doc_rates[self.tariff_ix[&s.tariff_id] as usize].is_zero(RG_ZR_SOCIAL);
                let chosen: Vec<&TypeSub> = if let Some(a) = p.get("subscribers").and_then(|v| v.as_array()) {
                    a.iter().filter_map(|x| x.as_u64()).map(|x| &self.w.types[x as usize % self.pop.b]).collect()
                } else {
                    let mut c: Vec<&TypeSub> = self.w.types.iter().filter(|s| s.home_cluster == cluster && s.status == "active" && !taken.contains(&(s.idx as u64))).collect();
                    c.sort_by(|a, b| (&b.activation_date, &b.msisdn).cmp(&(&a.activation_date, &a.msisdn)));
                    let k = (n as f64 * 5.0 / 8.0).round() as usize;
                    let mut out: Vec<&TypeSub> = c.iter().copied().filter(|s| !zero(s)).take(k).collect();
                    out.extend(c.iter().copied().filter(|s| zero(s)).take(n - k));
                    out
                };
                if chosen.is_empty() {
                    return Err(format!("クラスタ {cluster} に使える回線がない"));
                }
                let idxs: Vec<usize> = if let Some(a) = p.get("subscribers").and_then(|v| v.as_array()) {
                    a.iter().filter_map(|x| x.as_u64()).map(|x| x as usize).collect()
                } else {
                    chosen.iter().map(|s| s.idx).collect()
                };
                let nz = chosen.iter().filter(|s| !zero(s)).count();
                targets.insert("cluster".into(), json!(cluster));
                targets.insert("subscriber_idx".into(), json!(idxs));
                targets.insert("lines".into(), json!(chosen.len()));
                targets.insert("lines_on_non_zero_rated_tariff".into(), json!(nz));
            }
            "delay" | "stall" | "surge" | "decline" => {
                let lab = pick_element(&mut rng, &p, &mediation, &self.els, &self.by_label)?;
                let labs: Vec<String> = if lab == "all" { mediation.iter().map(|e| self.els[*e].label.clone()).collect() } else { vec![lab] };
                targets.insert("elements".into(), json!(labs));
                match kind.as_str() {
                    "delay" => { p.entry("minutes").or_insert(json!(30)); }
                    "surge" => { p.entry("factor").or_insert(json!(3.0)); }
                    "decline" => { p.entry("per_hour").or_insert(json!(0.05)); }
                    _ => {}
                }
            }
            other => return Err(format!("知らない種類: {other}")),
        }
        self.injections[i].params = p;
        self.injections[i].targets = targets;
        if kind == "duplicate" {
            self.reprocess(i, t, &mut rng);
        }
        if kind == "tariff" {
            self.refresh_rates(t, &mut crate::out::NullMessages);
        }
        Ok(())
    }

    /// 読み直し: windows があれば、装置ごとにその時間帯の区切りのファイル。無ければ直近 lookback 分。
    /// このプロセスが受け持つ装置のファイルだけ。
    fn reprocess(&mut self, i: usize, t: i64, rng: &mut SmallRng) {
        let windows = self.injections[i].params.get("windows").cloned();
        let lookback = self.injections[i].params.get("lookback_minutes").and_then(|v| v.as_f64()).unwrap_or(60.0);
        let labs = to_strs(self.injections[i].targets.get("elements"));
        let mut picked = vec![];
        for lab in labs {
            let ne = self.by_label[&lab];
            if !self.owns(ne) {
                continue;
            }
            let hist = self.history.get(&ne).cloned().unwrap_or_default();
            let old: Vec<_> = if let Some(w) = &windows {
                let lo = w[&lab][0].as_i64().unwrap();
                let hi = w[&lab][1].as_i64().unwrap();
                hist.into_iter().filter(|f| lo <= f.slot && f.slot < hi && !f.lost).collect()
            } else {
                hist.into_iter().filter(|f| f.created as f64 >= t as f64 - lookback * 60.0 && !f.lost).collect()
            };
            let when = t - rng.gen_range(5..=30);
            self.log(when, ne, "WARN", "mediation", "REPROCESS_START", &[("files", old.len().to_string())],
                     "collector restarted from stale checkpoint, re-reading files already delivered");
            picked.extend(old);
        }
        picked.sort_by(|a, b| (&self.els[a.ne].host, a.slot, a.created).cmp(&(&self.els[b.ne].host, b.slot, b.created)));
        for (k, f) in picked.into_iter().enumerate() {
            self.copy_later(t + k as i64 * 11, f, i);
        }
    }

    // ---------------------------------------------------------------- OCS

    pub fn refresh_rates(&mut self, t: i64, msgs: &mut dyn Messages) {
        let Some(ocs) = self.ocs.clone() else { return };
        for ti in 0..self.tariff_ids.len() {
            let tid = self.tariff_ids[ti].clone();
            let cfg = match ocs_get(&ocs, &tid) {
                Ok(c) => c,
                Err(e) => {
                    eprintln!("{}", json!({"warn": format!("OCS を読めない: {e}")}));
                    return;
                }
            };
            let mut unit = HashMap::new();
            for r in cfg["rates"].as_array().unwrap() {
                unit.insert(r["rating_group"].as_str().unwrap().to_string(), (r["unit_size"].as_i64().unwrap(), to_paise(&r["price_per_unit"])));
            }
            let zero: Vec<String> = cfg["zero_rated_groups"].as_array().map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default();
            // 文書に無い区分は文書の値のまま
            let mut rates = self.doc_rates[ti].clone();
            let fresh = rates_from(&unit, &zero);
            for (k, _) in &unit {
                let g = rg_of(k) as usize;
                rates.unit[g] = fresh.unit[g];
            }
            rates.zero = fresh.zero;
            self.rates[ti] = rates;
            let v = cfg["active_version"].as_i64().unwrap_or(0);
            let prev = self.active_version[ti];
            self.active_version[ti] = v;
            if prev != 0 && prev != v {
                let ver = cfg["versions"].as_array().and_then(|a| a.iter().find(|x| x["config_version"].as_i64() == Some(v))).cloned().unwrap_or(json!({}));
                if self.leader {
                    let by = ver["released_by"].as_str().unwrap_or("u_relops_01").to_string();
                    let cr = ver["change_ref"].as_str().map(String::from).unwrap_or(format!("CR-{v}"));
                    let note = ver["note"].as_str().filter(|s| !s.is_empty()).unwrap_or("version change").to_string();
                    let cfg_ne = self.cfg_ne;
                    self.log(t, cfg_ne, "INFO", "charging", "TARIFF_RELEASE",
                             &[("tariff", tid.clone()), ("config_version", v.to_string()), ("released_by", by)],
                             &format!("charging config release {cr} applied: {note}"));
                }
                for i in self.active_of("tariff") {
                    if self.injections[i].targets["tariff_id"].as_str() == Some(tid.as_str()) && Some(v) == self.injections[i].targets["good_version"].as_i64() {
                        self.stop(i, t, true, msgs);
                    }
                }
            }
        }
    }

    // ---------------------------------------------------------------- 障害の指示のファイル

    /// `opsim.inject` が書いた指示を読み、起こしたり止めたりする。読んだら状態のファイルを書く。
    pub fn read_control(&mut self, dir: &Path, t: i64, last_mtime: &mut i128, msgs: &mut dyn Messages) {
        let p = dir.join(CONTROL_FILE);
        let Ok(meta) = std::fs::metadata(&p) else { return };
        let m = meta.modified().map(|x| x.duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos() as i128).unwrap_or(0)).unwrap_or(0);
        if m == *last_mtime {
            return;
        }
        let Ok(doc) = std::fs::read(&p).map_err(|_| ()).and_then(|b| serde_json::from_slice::<Value>(&b).map_err(|_| ())) else { return };
        *last_mtime = m;
        // 流量(操作ページか opsim.inject rate が書く): 山の毎秒の件数と、1日の波を使うか。止めずにその場で変える
        if let Some(r) = doc["rate"].as_object() {
            if let Some(p) = r.get("peak_rate").and_then(|v| v.as_f64()) {
                self.peak_rate = p.max(0.0) / self.shards as f64;
            }
            if let Some(f) = r.get("flat").and_then(|v| v.as_bool()) {
                self.flat = f;
            }
        }
        for item in doc["items"].as_array().cloned().unwrap_or_default() {
            let id = item["id"].as_str().unwrap_or("").to_string();
            let stop_req = !item["stop_requested_at"].is_null();
            match self.inj_ix.get(&id).copied() {
                None if !stop_req => {
                    self.start(&item, t, msgs);
                }
                Some(i) if self.injections[i].status == "active" && stop_req => self.stop(i, t, false, msgs),
                _ => {}
            }
        }
        self.write_status(dir);
    }

    pub fn write_status(&self, dir: &Path) {
        atomic_write(&dir.join("status.json"), self.status_json().as_bytes());
    }

    /// 障害ごとの状態(被害の数を含む)。操作ページが毎秒読む
    pub fn status_json(&self) -> String {
        let mut v = Map::new();
        for inj in &self.injections {
            v.insert(inj.id.clone(), inj.view());
        }
        Value::Object(v).to_string()
    }

    // ---------------------------------------------------------------- 状態

    pub fn state(&self) -> Value {
        let settle: Map<String, Value> = self.settle.iter().map(|((p, d), rows)| {
            (format!("{p}|{d}"), json!(rows.iter().map(|(rg, (c, a, l))| (RGS[*rg as usize].to_string(), json!([c, a, l]))).collect::<Map<_, _>>()))
        }).collect();
        let ours: Map<String, Value> = self.ours.iter().map(|((p, d), rows)| {
            (format!("{p}|{d}"), json!(rows.iter().map(|(rg, (c, a))| (RGS[*rg as usize].to_string(), json!([c, a]))).collect::<Map<_, _>>()))
        }).collect();
        let tl: Map<String, Value> = self.tariff_label.iter().map(|(t, l)| (self.tariff_ids[*t as usize].clone(), json!(self.labels[*l as usize]))).collect();
        let injections: Vec<Value> = self.injections.iter().map(|i| json!({"id": i.id, "kind": i.kind, "params": i.params,
            "started_at": i.started_at, "until": i.until, "targets": i.targets, "counts": i.counts, "status": i.status, "error": i.error})).collect();
        json!({"time": self.gen_until, "seq": self.seq, "counter": self.counter, "last_created": self.last_created,
               "recharge_no": self.recharge_no, "id_tag": self.id_tag, "log_no": self.log_no, "settle": settle, "ours": ours,
               "next_sync": self.next_sync, "tariff_label": tl, "carry": self.carry, "injections": injections,
               "subscribers": self.pop.n, "replicas": self.pop.r, "shard": self.shard, "shards": self.shards,
               "complaints": self.complaints_state()})
    }

    pub fn load_state(&mut self, st: &Value) {
        let m = |k: &str| st[k].as_object().cloned().unwrap_or_default();
        self.seq = m("seq").into_iter().map(|(k, v)| (k, v.as_i64().unwrap())).collect();
        self.counter = m("counter").into_iter().map(|(k, v)| (k, v.as_u64().unwrap())).collect();
        self.last_created = m("last_created").into_iter().map(|(k, v)| (k, v.as_i64().unwrap())).collect();
        self.recharge_no = st["recharge_no"].as_u64().unwrap_or(0);
        self.id_tag = st["id_tag"].as_str().unwrap_or("").to_string();
        self.log_no = st["log_no"].as_u64().unwrap_or(0);
        self.settle.clear();
        for (k, rows) in m("settle") {
            let (p, d) = k.split_once('|').unwrap();
            let e = self.settle.entry((p.to_string(), d.parse().unwrap())).or_default();
            for (rg, v) in rows.as_object().unwrap() {
                let labs = v[2].as_array().unwrap().iter().map(|x| x.as_str().unwrap().to_string()).collect();
                e.insert(rg_of(rg), (v[0].as_i64().unwrap(), v[1].as_i64().unwrap(), labs));
            }
        }
        self.ours.clear();
        for (k, rows) in m("ours") {
            let (p, d) = k.split_once('|').unwrap();
            let e = self.ours.entry((p.to_string(), d.parse().unwrap())).or_default();
            for (rg, v) in rows.as_object().unwrap() {
                e.insert(rg_of(rg), (v[0].as_i64().unwrap(), v[1].as_i64().unwrap()));
            }
        }
        self.next_sync = m("next_sync").into_iter().map(|(k, v)| (k, v.as_i64().unwrap())).collect();
        for (t, l) in m("tariff_label") {
            let li = self.label_of(l.as_str().unwrap());
            if let Some(ti) = self.tariff_ix.get(&t).copied() {
                self.tariff_label.insert(ti, li);
            }
        }
        self.carry = m("carry").into_iter().map(|(k, v)| (k, v.as_f64().unwrap())).collect();
        if !st["complaints"].is_null() {
            self.load_complaints(&st["complaints"]);
        }
        self.gen_until = st["time"].as_f64();
        self.injections.clear();
        self.inj_ix.clear();
        for v in st["injections"].as_array().cloned().unwrap_or_default() {
            let id = v["id"].as_str().unwrap().to_string();
            let label = self.label_of(&id);
            let inj = Inj {
                id: id.clone(), kind: v["kind"].as_str().unwrap().into(), params: v["params"].as_object().cloned().unwrap_or_default(),
                started_at: v["started_at"].as_i64().unwrap_or(0), until: v["until"].as_i64(),
                targets: v["targets"].as_object().cloned().unwrap_or_default(),
                counts: v["counts"].as_object().map(|o| o.iter().map(|(k, x)| (k.clone(), x.as_i64().unwrap_or(0))).collect()).unwrap_or_default(),
                status: v["status"].as_str().unwrap_or("").into(), error: v["error"].as_str().unwrap_or("").into(), label,
            };
            self.injections.push(inj);
            self.inj_ix.insert(id, self.injections.len() - 1);
        }
        self.reindex();
    }

    /// 残高と最後に使った時刻(加入者の番号の順に、全員分)
    pub fn arrays_bytes(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity(self.bal.len() * 16);
        for v in &self.bal {
            out.extend_from_slice(&v.to_le_bytes());
        }
        for v in &self.last {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out
    }

    pub fn load_arrays(&mut self, raw: &[u8]) {
        let n = self.bal.len();
        if raw.len() == n * 16 {
            for i in 0..n {
                self.bal[i] = i64::from_le_bytes(raw[i * 8..i * 8 + 8].try_into().unwrap());
                self.last[i] = i64::from_le_bytes(raw[(n + i) * 8..(n + i) * 8 + 8].try_into().unwrap());
            }
            return;
        }
        // 途中までしか書かれていない(書き込みが届く前に落ちた)。読める分の残高だけ使い、残りは期間の始まりの残高で
        // 続ける(その加入者は、受ける側で残高のつながりが切れて見える)。止まり続けるよりよい
        let k = (raw.len() / 8).min(n);
        for i in 0..k {
            self.bal[i] = i64::from_le_bytes(raw[i * 8..i * 8 + 8].try_into().unwrap());
        }
        eprintln!("{}", serde_json::json!({"warning": "state.bin が途中まで", "bytes": raw.len(), "expected": n * 16,
                                           "balances_kept": k, "balances_reset": n - k}));
    }
}

pub fn ocs_get(ocs: &str, tid: &str) -> Result<Value, String> {
    ureq::get(&format!("{ocs}/tariff-config/{tid}")).call().map_err(|e| e.to_string())?.into_json().map_err(|e| e.to_string())
}

pub fn atomic_write(p: &Path, data: &[u8]) {
    if let Some(d) = p.parent() {
        std::fs::create_dir_all(d).unwrap();
    }
    let tmp = p.with_extension(format!("tmp{}", std::process::id()));
    // 中身を置き場まで書き切ってから名前を替える(共有(SMB)は書いた分を手元に溜める。溜めたまま落ちると、
    // 名前だけ替わって中身が途中までのファイルが残る)
    let mut f = std::fs::File::create(&tmp).unwrap();
    std::io::Write::write_all(&mut f, data).unwrap();
    f.sync_all().unwrap();
    drop(f);
    std::fs::rename(&tmp, p).unwrap();
}
