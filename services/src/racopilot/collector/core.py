"""collector。受け取る側の inbox(SFTP の inbox に当たる場所)を見張り、届いたファイルを拾って、取り込みの入口に渡す。

本物の通信会社では、中継の仕組みが利用記録のファイルを、相手先が精算のファイルを、受け取る側の inbox に置く
(`docs/contracts.md` 4章)。置く側は隠した名前(先頭が `.`)で書き終えてから、本当の名前に付け替える。
collector は、付け替えの済んだ(完成した)ファイルだけを、届いた順(ファイルの時刻、名前)に拾う。

- `USG_*.csv` → `op.usage.csv`、`USG_*.dat` → `op.usage.fw`(キーはファイル名)、`STL_*.csv` → `op.settlement`
  (キーは見出しの行の相手先)。1行が1メッセージ。ヘッダ `line_no`(1始まり)。
- Kafka の記録の時刻は、ファイルの時刻(inbox に届いた時刻)。取り込みはこれを「届いた時刻」にする。
- 送り終えた(ブローカーが受け取った)ファイルは、アーカイブの場所の `<届いた日>/` に移す。送れなかったら移さず、
  次の回にもう一度送る。送った後・移す前に落ちると、同じファイルをもう一度送る(取り込みと検査は、同じ record_id を
  再送として扱う)。
- 名前の分からないファイルは、アーカイブの場所の `rejected/` に移す(中身は送らない)。
- アーカイブは `COLLECTOR_KEEP_DAYS` 日で消す。

環境変数: KAFKA_BOOTSTRAP, COLLECTOR_INBOX(inbox), COLLECTOR_ARCHIVE(アーカイブ), COLLECTOR_POLL_SECONDS(1),
COLLECTOR_KEEP_DAYS(3)。
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("racopilot.collector")

_USAGE = re.compile(r"^USG_[A-Za-z0-9-]+_\d{8}_\d{6}\.(csv|dat)$")
_SETTLEMENT = re.compile(r"^STL_[A-Za-z0-9]+_\d{8}\.csv$")


@dataclass
class Landed:
    path: Path
    name: str
    mtime: float


def landed(inbox: Path) -> list[Landed]:
    """完成したファイル(隠した名前でないもの)を、届いた順に。"""
    out = []
    for p in inbox.rglob("*"):
        if p.name.startswith(".") or not p.is_file():
            continue
        try:
            out.append(Landed(p, p.name, p.stat().st_mtime))
        except FileNotFoundError:  # 拾う前に消えた
            continue
    out.sort(key=lambda f: (f.mtime, f.name))
    return out


def route(name: str, lines: list[str]) -> tuple[str, str] | None:
    """→ (トピック, キー)。分からないファイルは None。"""
    if _USAGE.match(name):
        return ("op.usage.csv" if name.endswith(".csv") else "op.usage.fw"), name
    if _SETTLEMENT.match(name):
        head = lines[0].split(",") if lines else []
        partner = head[2] if len(head) >= 4 and head[0] == "#HDR" else name.split("_")[1]
        return "op.settlement", partner
    return None


class KafkaOut:
    """冪等なプロデューサ。ファイルごとに、ブローカーが全部を受け取ったかを確かめる。"""

    def __init__(self, bootstrap: str):
        from confluent_kafka import Producer

        self.failed = 0
        self.producer = Producer({
            "bootstrap.servers": bootstrap, "enable.idempotence": True, "acks": "all", "linger.ms": 20,
            "compression.type": "lz4", "client.id": "racopilot-collector",
        })

    def _done(self, err, _msg) -> None:
        if err is not None:
            self.failed += 1

    def send_file(self, topic: str, key: str, lines: list[str], when_ms: int) -> bool:
        self.failed = 0
        k = key.encode()
        for n, line in enumerate(lines, 1):
            while True:
                try:
                    self.producer.produce(topic, key=k, value=line.encode("utf-8"), headers=[("line_no", str(n).encode())],
                                          timestamp=when_ms, on_delivery=self._done)
                    break
                except BufferError:
                    self.producer.poll(0.2)
            self.producer.poll(0)
        left = self.producer.flush(60)
        return left == 0 and self.failed == 0


def _move(path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / path.name
    if target.exists():  # 同じ名前がまた届いた(送り直し)。前のアーカイブを残し、番号を付けて置く
        i = 1
        while (dest_dir / f"{path.name}.{i}").exists():
            i += 1
        target = dest_dir / f"{path.name}.{i}"
    shutil.move(str(path), target)


def collect_once(inbox: Path, archive: Path, out, limit: int = 1000) -> dict:
    """1回のポーリング。→ {files, lines, rejected, failed}"""
    res = {"files": 0, "lines": 0, "rejected": 0, "failed": 0}
    for f in landed(inbox)[:limit]:
        try:
            text = f.path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            _move(f.path, archive / "rejected")
            res["rejected"] += 1
            log.warning("collector: %s は UTF-8 でない。控えの rejected に移した", f.name)
            continue
        except FileNotFoundError:
            continue
        lines = text.splitlines()
        r = route(f.name, lines)
        if r is None or not lines:
            _move(f.path, archive / "rejected")
            res["rejected"] += 1
            log.warning("collector: %s は知らない名前か空。控えの rejected に移した", f.name)
            continue
        topic, key = r
        if not out.send_file(topic, key, lines, int(f.mtime * 1000)):
            res["failed"] += 1
            log.error("collector: %s を送れなかった。次の回にもう一度送る", f.name)
            break  # 届いた順を守るため、後のファイルは次の回に回す
        _move(f.path, archive / time.strftime("%Y%m%d", time.gmtime(f.mtime)))
        res["files"] += 1
        res["lines"] += len(lines)
    return res


def prune(archive: Path, keep_days: int, now: float | None = None) -> int:
    """アーカイブの日ごとの場所のうち、keep_days より古いものを消す。"""
    cutoff = time.strftime("%Y%m%d", time.gmtime((now or time.time()) - keep_days * 86400))
    n = 0
    if not archive.exists():
        return 0
    for d in archive.iterdir():
        if d.is_dir() and d.name.isdigit() and len(d.name) == 8 and d.name < cutoff:
            shutil.rmtree(d)
            n += 1
    return n


def run(inbox: Path, archive: Path, out, poll: float = 1.0, keep_days: int = 3,
        stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    last_prune = 0.0
    total = {"files": 0, "lines": 0}
    last_report = time.time()
    while not stop.is_set():
        res = collect_once(inbox, archive, out)
        total["files"] += res["files"]
        total["lines"] += res["lines"]
        now = time.time()
        if now - last_prune > 3600:
            prune(archive, keep_days, now)
            last_prune = now
        if now - last_report >= 60:
            log.info("collector: この1分で %d ファイル、%d 行を渡した", total["files"], total["lines"])
            total = {"files": 0, "lines": 0}
            last_report = now
        if res["files"] < 1000:  # 溜まっていれば待たずに続ける
            stop.wait(poll)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    inbox = Path(os.environ.get("COLLECTOR_INBOX", "/inbox"))
    archive = Path(os.environ.get("COLLECTOR_ARCHIVE", "/archive"))
    inbox.mkdir(parents=True, exist_ok=True)
    run(inbox, archive, KafkaOut(os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")),
        float(os.environ.get("COLLECTOR_POLL_SECONDS", "1")), int(os.environ.get("COLLECTOR_KEEP_DAYS", "3")))
