//! 届け先: ファイルの置き場(手元のディレクトリか SFTP)と、1件ずつのメッセージ(Kafka か、過去づくりのファイル)。
//!
//! ファイルの置き方は SFTP のふつうの作法: 隠した名前(`.<名前>.part`)で書き終え、ファイルの時刻を届いた時刻に
//! してから、本当の名前に付け替える。受け取る側(collector)は隠した名前のファイルは拾わない。

use std::collections::HashSet;
use std::fs;
use std::io::{BufWriter, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};

pub trait Inbox {
    /// kind は usage か settlement。when は届いた時刻(ファイルの時刻にする)。
    fn put(&mut self, kind: &str, name: &str, body: &[u8], when: i64, sub: &str);
    /// 置いたまま、まだ拾われていない利用ファイルの数(受け取る側の速さに合わせるため)
    fn backlog(&mut self) -> usize {
        0
    }
}

pub struct LocalInbox {
    pub root: PathBuf,
    made: HashSet<PathBuf>,
}

impl LocalInbox {
    pub fn new(root: &Path) -> LocalInbox {
        LocalInbox { root: root.to_path_buf(), made: HashSet::new() }
    }
}

impl Inbox for LocalInbox {
    fn put(&mut self, kind: &str, name: &str, body: &[u8], when: i64, sub: &str) {
        let d = if sub.is_empty() { self.root.join(kind) } else { self.root.join(kind).join(sub) };
        if !self.made.contains(&d) {
            fs::create_dir_all(&d).expect("置き場を作れない");
            self.made.insert(d.clone());
        }
        let tmp = d.join(format!(".{name}.part"));
        fs::write(&tmp, body).expect("ファイルを書けない");
        let ft = filetime::FileTime::from_unix_time(when, 0);
        filetime::set_file_times(&tmp, ft, ft).expect("時刻を付けられない");
        fs::rename(&tmp, d.join(name)).expect("付け替えられない");
    }
    fn backlog(&mut self) -> usize {
        let mut n = 0;
        if let Ok(rd) = fs::read_dir(self.root.join("usage")) {
            for d in rd.flatten() {
                n += fs::read_dir(d.path()).map(|x| x.count()).unwrap_or(0);
            }
        }
        n
    }
}

/// 別の機械の inbox に SFTP で置く。相手の鍵は known_hosts で確かめる(載っていなければつながない)。
pub struct SftpInbox {
    _sess: ssh2::Session,
    sftp: ssh2::Sftp,
    root: String,
    made: HashSet<String>,
}

impl SftpInbox {
    /// url: sftp://<user>@<host>:<port>/<path>
    pub fn connect(url: &str, key: &Path, known_hosts: &Path) -> SftpInbox {
        let rest = url.strip_prefix("sftp://").expect("sftp:// で始めること");
        let (auth, path) = rest.split_once('/').unwrap_or((rest, ""));
        let (user, hostport) = auth.split_once('@').expect("user@host を書くこと");
        let (host, port) = hostport.split_once(':').map(|(h, p)| (h, p.parse::<u16>().unwrap())).unwrap_or((hostport, 22));
        let tcp = TcpStream::connect((host, port)).unwrap_or_else(|e| panic!("{host}:{port} につながらない: {e}"));
        let mut sess = ssh2::Session::new().unwrap();
        sess.set_tcp_stream(tcp);
        sess.handshake().expect("SSH の握手に失敗");
        let mut kh = sess.known_hosts().unwrap();
        kh.read_file(known_hosts, ssh2::KnownHostFileKind::OpenSSH).expect("known_hosts を読めない");
        let (hk, _) = sess.host_key().expect("相手の鍵が無い");
        match kh.check_port(host, port, hk) {
            ssh2::CheckResult::Match => {}
            other => panic!("{host}:{port} の鍵が known_hosts と合わない({other:?})"),
        }
        sess.userauth_pubkey_file(user, None, key, None).expect("鍵で入れない");
        let sftp = sess.sftp().expect("SFTP を開けない");
        SftpInbox { _sess: sess, sftp, root: format!("/{}", path.trim_end_matches('/')), made: HashSet::new() }
    }

    fn mkdirs(&mut self, d: &str) {
        if self.made.contains(d) {
            return;
        }
        let mut p = String::new();
        for part in d.trim_matches('/').split('/') {
            p.push('/');
            p.push_str(part);
            if self.made.contains(&p) {
                continue;
            }
            if self.sftp.stat(Path::new(&p)).is_err() {
                let _ = self.sftp.mkdir(Path::new(&p), 0o755);
            }
            self.made.insert(p.clone());
        }
    }
}

impl SftpInbox {
    /// 大きなファイル(加入者の台帳など)を、読みながら置く。
    pub fn put_stream(&mut self, kind: &str, sub: &str, src: &Path, when: i64) {
        let d = if sub.is_empty() { format!("{}/{kind}", self.root) } else { format!("{}/{kind}/{sub}", self.root) };
        self.mkdirs(&d);
        let name = src.file_name().unwrap().to_string_lossy().to_string();
        let tmp = format!("{d}/.{name}.part");
        {
            let mut f = self.sftp.create(Path::new(&tmp)).expect("SFTP で書けない");
            let mut r = std::io::BufReader::with_capacity(1 << 20, fs::File::open(src).unwrap());
            std::io::copy(&mut r, &mut f).expect("SFTP で書けない");
        }
        let st = ssh2::FileStat { size: None, uid: None, gid: None, perm: None, atime: Some(when as u64), mtime: Some(when as u64) };
        self.sftp.setstat(Path::new(&tmp), st).expect("時刻を付けられない");
        let fin = format!("{d}/{name}");
        let _ = self.sftp.unlink(Path::new(&fin)); // 置き直すときは前のものを消す
        self.sftp.rename(Path::new(&tmp), Path::new(&fin), None).expect("付け替えられない");
    }
}

impl Inbox for SftpInbox {
    fn put(&mut self, kind: &str, name: &str, body: &[u8], when: i64, sub: &str) {
        let d = if sub.is_empty() { format!("{}/{kind}", self.root) } else { format!("{}/{kind}/{sub}", self.root) };
        self.mkdirs(&d);
        let tmp = format!("{d}/.{name}.part");
        {
            let mut f = self.sftp.create(Path::new(&tmp)).expect("SFTP で書けない");
            f.write_all(body).expect("SFTP で書けない");
        }
        let st = ssh2::FileStat { size: None, uid: None, gid: None, perm: None, atime: Some(when as u64), mtime: Some(when as u64) };
        self.sftp.setstat(Path::new(&tmp), st).expect("時刻を付けられない");
        let fin = format!("{d}/{name}");
        if self.sftp.rename(Path::new(&tmp), Path::new(&fin), None).is_err() {
            // 同じ名前のファイルがまだ受け口に残っている(再送)。SFTP の付け替えは上書きしないので、前のものを消して置き直す
            let _ = self.sftp.unlink(Path::new(&fin));
            self.sftp.rename(Path::new(&tmp), Path::new(&fin), None).expect("付け替えられない");
        }
    }
    fn backlog(&mut self) -> usize {
        let mut n = 0;
        if let Ok(ds) = self.sftp.readdir(Path::new(&format!("{}/usage", self.root))) {
            for (p, _) in ds {
                n += self.sftp.readdir(&p).map(|x| x.len()).unwrap_or(0);
            }
        }
        n
    }
}

// ---------------------------------------------------------------- メッセージ

pub trait Messages {
    fn send(&mut self, when: i64, topic: &str, key: &str, line_no: u64, value: &str);
    fn poll(&mut self) {}
    fn errors(&self) -> u64 {
        0
    }
    fn close(&mut self) {}
}

/// 過去づくり: チャージとログを、プロセスごとのファイルに時刻の順に書く(あとで1本にまとめる)。eval.label は書かない。
pub struct DatasetMessages {
    rch: BufWriter<fs::File>,
    log: BufWriter<fs::File>,
    pub count_rch: u64,
    pub count_log: u64,
    last: (i64, i64),
}

impl DatasetMessages {
    pub fn new(dir: &Path, shard: usize) -> DatasetMessages {
        fs::create_dir_all(dir).unwrap();
        let open = |n: &str| BufWriter::with_capacity(1 << 20, fs::File::create(dir.join(format!("{n}.{shard}.tsv"))).unwrap());
        DatasetMessages { rch: open("recharges"), log: open("logs"), count_rch: 0, count_log: 0, last: (0, 0) }
    }
}

impl Messages for DatasetMessages {
    fn send(&mut self, when: i64, topic: &str, _key: &str, _line_no: u64, value: &str) {
        match topic {
            "op.recharge" => {
                assert!(when >= self.last.0, "チャージが時刻の順に並ばない");
                self.last.0 = when;
                writeln!(self.rch, "{when}\t{value}").unwrap();
                self.count_rch += 1;
            }
            "op.log" => {
                assert!(when >= self.last.1, "ログが時刻の順に並ばない");
                self.last.1 = when;
                writeln!(self.log, "{when}\t{value}").unwrap();
                self.count_log += 1;
            }
            _ => {}
        }
    }
    fn close(&mut self) {
        self.rch.flush().unwrap();
        self.log.flush().unwrap();
    }
}

/// 生きた送り手: Kafka に1件ずつ。同じキーは同じパーティション。時刻は届いた時刻(when)。
pub struct KafkaMessages {
    producer: rdkafka::producer::BaseProducer<Counter>,
}

pub struct Counter {
    pub errors: std::sync::atomic::AtomicU64,
}

impl rdkafka::ClientContext for Counter {}
impl rdkafka::producer::ProducerContext for Counter {
    type DeliveryOpaque = ();
    fn delivery(&self, r: &rdkafka::producer::DeliveryResult<'_>, _: ()) {
        if r.is_err() {
            self.errors.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        }
    }
}

impl KafkaMessages {
    pub fn new(bootstrap: &str) -> KafkaMessages {
        use rdkafka::config::ClientConfig;
        let producer = ClientConfig::new()
            .set("bootstrap.servers", bootstrap)
            .set("enable.idempotence", "true")
            .set("acks", "all")
            .set("linger.ms", "50")
            .set("compression.type", "lz4")
            .set("batch.size", "1000000")
            .set("queue.buffering.max.messages", "2000000")
            .set("client.id", "opsim-engine")
            .create_with_context(Counter { errors: std::sync::atomic::AtomicU64::new(0) })
            .expect("Kafka のプロデューサを作れない");
        KafkaMessages { producer }
    }
}

impl Messages for KafkaMessages {
    fn send(&mut self, when: i64, topic: &str, key: &str, line_no: u64, value: &str) {
        use rdkafka::message::{Header, OwnedHeaders};
        use rdkafka::producer::BaseRecord;
        let ln = line_no.to_string();
        loop {
            let rec = BaseRecord::to(topic).key(key).payload(value).timestamp(when * 1000)
                .headers(OwnedHeaders::new().insert(Header { key: "line_no", value: Some(ln.as_bytes()) }));
            match self.producer.send(rec) {
                Ok(()) => break,
                Err((rdkafka::error::KafkaError::MessageProduction(rdkafka::types::RDKafkaErrorCode::QueueFull), _)) => {
                    self.producer.poll(std::time::Duration::from_millis(100));
                }
                Err((e, _)) => panic!("Kafka に送れない: {e}"),
            }
        }
        self.producer.poll(std::time::Duration::from_millis(0));
    }
    fn poll(&mut self) {
        self.producer.poll(std::time::Duration::from_millis(0));
    }
    fn errors(&self) -> u64 {
        use rdkafka::producer::Producer;
        self.producer.context().errors.load(std::sync::atomic::Ordering::Relaxed)
    }
    fn close(&mut self) {
        use rdkafka::producer::Producer;
        let _ = self.producer.flush(std::time::Duration::from_secs(60));
    }
}

/// 試し: メッセージを JSON Lines で書く(Kafka なし)。
pub struct JsonlMessages {
    w: BufWriter<fs::File>,
}

impl JsonlMessages {
    pub fn new(p: &Path) -> JsonlMessages {
        JsonlMessages { w: BufWriter::new(fs::File::create(p).unwrap()) }
    }
}

impl Messages for JsonlMessages {
    fn send(&mut self, when: i64, topic: &str, key: &str, line_no: u64, value: &str) {
        let v = serde_json::json!({"when": when, "topic": topic, "key": key, "line_no": line_no, "value": value});
        writeln!(self.w, "{v}").unwrap();
    }
    fn close(&mut self) {
        self.w.flush().unwrap();
    }
}

/// 何も送らない(障害を選ぶ途中で料金を読み直すときなど)。
pub struct NullMessages;
impl Messages for NullMessages {
    fn send(&mut self, _: i64, _: &str, _: &str, _: u64, _: &str) {}
}
