"""collector。受け取る側の inbox(SFTP の inbox に当たる場所)を見張り、届いたファイルを拾って、取り込みの入口に渡す。

本物の通信会社では、中継の仕組みが利用記録のファイルを、相手先が精算のファイルを、受け取る側の inbox に置く
(`docs/reference/contracts.md` 4章)。置く側は隠した名前(先頭が `.`)で書き終えてから、本当の名前に付け替える。
collector は、付け替えの済んだ(完成した)ファイルだけを、届いた順(ファイルの時刻、名前)に拾う。

- `USG_*.csv` → `op.usage.csv`、`USG_*.dat` → `op.usage.fw`(キーはファイル名)、`STL_*.csv` → `op.settlement`
  (キーは見出しの行の相手先)。1行が1メッセージ。ヘッダ `line_no`(1始まり)。
- Kafka の記録の時刻は、ファイルの時刻(inbox に届いた時刻)。取り込みはこれを「届いた時刻」にする。
- 送り終えた(ブローカーが受け取った)ファイルは消す。中身は Kafka にあり、そこから取り込み・ストアへ進むので、
  inbox に写しを残す理由がない。送れなかったら消さず、次の回にもう一度送る。送った後・消す前に落ちると、同じ
  ファイルをもう一度送る(取り込みと検査は、同じ record_id を再送として扱う)。
- 名前の分からないファイル・UTF-8 でないファイルは送らず、はじいた置き場(`COLLECTOR_REJECTED`)に移して残す。
  中身はどこにも入っていないので、人が見て消す。

環境変数: KAFKA_BOOTSTRAP, COLLECTOR_INBOX(inbox), COLLECTOR_REJECTED(はじいた置き場), COLLECTOR_POLL_SECONDS(1)、
METRICS_PORT(進み具合の数字の口。`racopilot.metrics`)。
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

from prometheus_client import Counter, Gauge

from racopilot.copilot.guard import letter_digest, passes

log = logging.getLogger("racopilot.collector")

# 進み具合の数字(racopilot.metrics が出す)
LINES = Counter("racopilot_collector_lines", "Kafka に渡した行(ブローカーが受け取ったもの)", ["topic"])
FILES = Counter("racopilot_collector_files", "Kafka に渡したファイル", ["topic"])
REJECTED = Counter("racopilot_collector_rejected_files", "はじいた置き場に移したファイル")
FAILED = Counter("racopilot_collector_send_failures", "送れずに次の回に回したファイル")
WAITING = Gauge("racopilot_collector_inbox_files", "inbox で拾われるのを待っているファイル")

_USAGE = re.compile(r"^USG_[A-Za-z0-9-]+_\d{8}_\d{6}\.(csv|dat)$")
_SETTLEMENT = re.compile(r"^STL_[A-Za-z0-9]+_\d{8}\.csv$")



def _safe(name: str) -> str:
    """ログに書くファイル名。番号などに見える名前(平文かもしれない)はハッシュにする。"""
    return name if passes(name) else "F-" + letter_digest(name, 12)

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
    if target.exists():  # 同じ名前がまた届いた。前のものを残し、番号を付けて置く
        i = 1
        while (dest_dir / f"{path.name}.{i}").exists():
            i += 1
        target = dest_dir / f"{path.name}.{i}"
    shutil.move(str(path), target)


def collect_once(inbox: Path, rejected: Path, out, limit: int = 1000) -> dict:
    """1回のポーリング。→ {files, lines, rejected, failed}"""
    res = {"files": 0, "lines": 0, "rejected": 0, "failed": 0}
    files = landed(inbox)
    WAITING.set(len(files))
    for f in files[:limit]:
        try:
            text = f.path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            _move(f.path, rejected)
            res["rejected"] += 1
            REJECTED.inc()
            WAITING.dec()
            log.warning("collector: %s は UTF-8 でない。はじいた置き場に移した", _safe(f.name))
            continue
        except FileNotFoundError:
            continue
        lines = text.splitlines()
        r = route(f.name, lines)
        if r is None or not lines:
            _move(f.path, rejected)
            res["rejected"] += 1
            REJECTED.inc()
            WAITING.dec()
            log.warning("collector: %s は知らない名前か空。はじいた置き場に移した", _safe(f.name))
            continue
        topic, key = r
        if not out.send_file(topic, key, lines, int(f.mtime * 1000)):
            res["failed"] += 1
            FAILED.inc()
            log.error("collector: %s を送れなかった。次の回にもう一度送る", _safe(f.name))
            break  # 届いた順を守るため、後のファイルは次の回に回す
        f.path.unlink(missing_ok=True)
        res["files"] += 1
        res["lines"] += len(lines)
        FILES.labels(topic).inc()
        LINES.labels(topic).inc(len(lines))
        WAITING.dec()
    return res


def run(inbox: Path, rejected: Path, out, poll: float = 1.0, stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    total = {"files": 0, "lines": 0}
    last_report = time.time()
    while not stop.is_set():
        res = collect_once(inbox, rejected, out)
        total["files"] += res["files"]
        total["lines"] += res["lines"]
        now = time.time()
        if now - last_report >= 60:
            log.info("collector: この1分で %d ファイル、%d 行を渡した", total["files"], total["lines"])
            total = {"files": 0, "lines": 0}
            last_report = now
        if res["files"] < 1000:  # 溜まっていれば待たずに続ける
            stop.wait(poll)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    inbox = Path(os.environ.get("COLLECTOR_INBOX", "/inbox"))
    rejected = Path(os.environ.get("COLLECTOR_REJECTED", "/rejected"))
    inbox.mkdir(parents=True, exist_ok=True)
    from ..metrics import serve

    serve()
    run(inbox, rejected, KafkaOut(os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")),
        float(os.environ.get("COLLECTOR_POLL_SECONDS", "1")))
