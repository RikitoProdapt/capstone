"""Kafka から読む薄いループ。中身は core.apply_batch。

「検知をまとめて呼ぶ」部分は、Kafka から写し取った同じ入力で `tests/data_real_run_test.py` が通している。

- `isolation.level=read_committed`:Flink が確定した記録だけを読む。
- 自動コミットは切る。ストアに入れ終わってから、同期でオフセットを進める。
  途中で落ちたら同じバッチをもう一度読むが、ID で重複を除くので結果は変わらない。
- 利用記録が入ったら、そのバッチの中で程度側の部品を作り直す。アラームが変わったら、取り込み終えたところで
  incident-builder に「まとめる」を頼む(記録の到着がきっかけ。時計では起こさない)。まとめ直しは別のプロセスで動き、
  ここでは待たない(`builder.py`)。

## 「まとめる」をまとめて呼ぶ(`Detection`)

「まとめる」はバッチごとには呼ばない。溜まった記録を読んでいる間は、バッチごとに検知しても、次のバッチですぐ古くなる結果を
作り直すだけになる(14日分を一度に流したとき、3万件のアラームを入れるのに、バッチごとの「まとめる」で6分かかった)。
呼ぶのは、追いついたとき(読める記録がもう無い、またはバッチが満杯でなかった)だけ。追いつく前のストアで検知すると、
取り込み終われば存在しないインシデントを作っては消すことになる(実際の流れで、1回の取り込みの間に 95 個)。
人が決める間隔や件数は無い。
追いつけない状態が続く間は、検知は動かない。その遅れは `pipeline_progress` で見える。
"""
from __future__ import annotations

import json
import logging
import traceback
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from prometheus_client import Counter, Histogram

from ..analytics import AnalyticsStore
from .core import TOPICS, BatchResult, Message, apply_batch

log = logging.getLogger(__name__)
RETRY_AFTER_S = 60      # まとめ直しが落ちたあと、やり直すまでの間
# incident-builder(「まとめる」)の進み具合の数字(racopilot.metrics が出す)
BUILDS = Counter("racopilot_incident_builder_runs", "「まとめる」を呼んだ回数", ["outcome"])
BUILD_SECONDS = Histogram("racopilot_incident_builder_seconds", "「まとめる」の1回にかかった時間",
                          buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600))
Hook = Callable[..., object]


def default_hook() -> Hook:
    from ..detector import on_alarms_changed

    return on_alarms_changed


class Detection:
    """アラームが変わったことを覚えておき、「まとめる」をまとめて呼ぶ。

    程度側はここでは動かない。程度側のキャッシュは別のプロセスが見回って作り直し(`racopilot.degree.refresh`)、
    表は見る人か見張りのエージェントが問い合わせた時に作る(`racopilot.degree.tables`)。
    """

    def __init__(self, store: AnalyticsStore, pg_dsn: str, on_alarms: Hook | None):
        self.store, self.pg_dsn, self.on_alarms = store, pg_dsn, on_alarms
        self.alarms = False
        self.ingest_seconds = 0.0           # 前回の検知の後、取り込みに使った時間
        self.last_seconds = 0.0             # 前回の検知にかかった時間
        self.runs = 0
        self.failures = 0
        self.retry_at = 0.0                 # 失敗したら、この時刻(perf_counter)まではやり直さない

    def note(self, result: BatchResult, ingest_seconds: float = 0.0) -> None:
        self.alarms = self.alarms or bool(result.alarm_ids)
        self.ingest_seconds += ingest_seconds

    def due(self, caught_up: bool) -> bool:
        """「まとめる」を呼ぶのは、届いている分を取り込み終えたときだけ。

        たまった分を取り込んでいる途中では、後のバッチで消えるアラームがまだ開いている。そこでまとめると、
        取り込み終われば存在しないインシデントを作っては消すことになる。追いつけない状態が続く間の遅れは
        `pipeline_progress` に出る。
        """
        return bool(caught_up and self.alarms and time.perf_counter() >= self.retry_at)

    def run(self) -> None:
        """「まとめる」を呼ぶ。失敗で取り込みを止めない(次にアラームが変わった時にもう一度動く)。"""
        started = time.perf_counter()
        self.alarms, self.ingest_seconds = False, 0.0
        if self.on_alarms is not None:
            try:
                self.on_alarms(self.store, self.pg_dsn)
            except Exception as exc:  # noqa: BLE001
                self.failures += 1
                BUILDS.labels("failed").inc()
                # まとめ直しは1つのトランザクションなので、落ちたら何も書かれていない。アラームが変わるのを待たずに、
                # 間を空けてやり直す(落ちたままだと、次にアラームが変わるまで incident が古いまま残る)
                self.alarms = True
                self.retry_at = time.perf_counter() + RETRY_AFTER_S
                log.error("bundling failed: %s at %s; retrying in %ds", type(exc).__name__, _where(exc), RETRY_AFTER_S)
                _count_run(self.pg_dsn, ok=False)
            else:
                BUILDS.labels("ok").inc()
                _count_run(self.pg_dsn, ok=True)
        self.last_seconds = time.perf_counter() - started
        BUILD_SECONDS.observe(self.last_seconds)
        self.runs += 1


def _where(exc: BaseException) -> str:
    """どこで落ちたか(最後の3つの呼び出しのファイルと行)。例外の文は出さない(記録の値や問い合わせが載りうる)。"""
    frames = traceback.extract_tb(exc.__traceback__)[-3:]
    code = getattr(exc, "code", None)            # ClickHouse の例外は番号を持つ
    where = " <- ".join(f"{Path(f.filename).name}:{f.lineno}:{f.name}" for f in reversed(frames))
    return f"{where} (code {code})" if code is not None else where


def _count_run(pg_dsn: str, *, ok: bool) -> None:
    """「まとめる」の1回を、運用の指標の detector の行に数える(成功は records、失敗は errors と last_error_at)。

    成功も数えるのは、落ちた後に直ったかどうか(`updated_at` と `last_error_at` のどちらが新しいか)と、
    失敗の割合(errors / (records + errors))を出すため。数えるのに失敗しても取り込みは止めない。
    """
    try:
        import psycopg

        with psycopg.connect(pg_dsn) as conn:
            conn.execute(
                "INSERT INTO pipeline_progress (component, records, errors, updated_at, last_error_at) "
                "VALUES ('detector', %(ok)s, %(bad)s, now(), CASE WHEN %(bad)s > 0 THEN now() END) "
                "ON CONFLICT (component) DO UPDATE SET records = pipeline_progress.records + EXCLUDED.records, "
                "errors = pipeline_progress.errors + EXCLUDED.errors, updated_at = now(), "
                "last_error_at = COALESCE(EXCLUDED.last_error_at, pipeline_progress.last_error_at)",
                {"ok": int(ok), "bad": int(not ok)})
    except Exception as exc:  # noqa: BLE001
        log.error("could not count the detector run: %s", type(exc).__name__)


def after_batch(result: BatchResult, store: AnalyticsStore, pg_dsn: str, on_alarms: Hook | None) -> None:
    """1つのバッチのすぐ後に「まとめる」を呼ぶ(テスト用。Kafka のループは `Detection` でまとめて呼ぶ)。"""
    detection = Detection(store, pg_dsn, on_alarms)
    detection.note(result)
    if detection.due(caught_up=True):
        detection.run()


class Timing:
    """手順ごとにかかった時間を足し、30 秒ごとにログに出す(どこで待っているかを見るため)。"""

    def __init__(self, every: float = 30.0):
        self.every, self.started = every, time.perf_counter()
        self.seconds: dict[str, float] = {}
        self.records = 0

    def add(self, step: str, since: float) -> float:
        now = time.perf_counter()
        self.seconds[step] = self.seconds.get(step, 0.0) + now - since
        return now

    def maybe_log(self) -> None:
        elapsed = time.perf_counter() - self.started
        if elapsed < self.every:
            return
        steps = " ".join(f"{k} {v / elapsed:.0%}" for k, v in sorted(self.seconds.items()))
        log.info("loader: %.0f records/s; time spent: %s", self.records / elapsed, steps)
        self.started, self.seconds, self.records = time.perf_counter(), {}, 0


class LoadedOut:
    """ストアに入れ終えたファイルごとの件数を `ra.loaded` に出す(ライブの画面の「ストアへ」。docs/reference/contracts.md)。

    入れ終えてオフセットを進めた後に出す。出せなくても取り込みは止めない(画面の印が遅れるか欠けるだけ)。
    落ちて同じバッチを読み直すと、同じ件数をもう一度出す(読む側は、ファイルの件数を上限にして数える)。
    """

    TOPIC = "ra.loaded"

    def __init__(self, bootstrap: str):
        from confluent_kafka import Producer

        self.producer = Producer({"bootstrap.servers": bootstrap, "linger.ms": 50, "client.id": "racopilot-loader"})

    def send(self, files: dict[str, int]) -> None:
        now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        for name, count in files.items():
            try:
                self.producer.produce(self.TOPIC, key=name.encode(),
                                      value=json.dumps({"source_file": name, "count": count, "loaded_at": now}).encode())
            except BufferError:
                log.warning("loader: ra.loaded の送り待ちが一杯。%s の件数を出さなかった", name)
        self.producer.poll(0)


def run(bootstrap: str, store: AnalyticsStore, pg_dsn: str, *, group_id: str = "racopilot-loader",
        stop: threading.Event | None = None, max_batch: int = 20_000) -> None:
    """`max_batch`: 1 回に読む件数の上限。ClickHouse は 1 回の insert ごとに part を作るので、小さく何度も入れると遅い
    (2,000 件では 1 件あたりの時間の 7 割が ClickHouse への insert だった。20,000 件で約 2 倍速い。2026-12-15 手元)。"""
    from confluent_kafka import Consumer

    from .builder import request

    consumer = Consumer({
        "bootstrap.servers": bootstrap, "group.id": group_id, "isolation.level": "read_committed",
        "enable.auto.commit": False, "auto.offset.reset": "earliest",
    })
    consumer.subscribe(list(TOPICS))
    loaded = LoadedOut(bootstrap)
    stop = stop or threading.Event()
    alarms_changed = False
    timing = Timing()
    try:
        while not stop.is_set():
            t = time.perf_counter()
            polled = consumer.consume(num_messages=max_batch, timeout=1.0)
            t = timing.add("consume", t)
            batch = [Message(m.topic(), m.value(), m.key().decode("utf-8", "replace") if m.key() else None)
                     for m in polled if m.error() is None]
            if batch:
                result = apply_batch(batch, store, pg_dsn)      # 例外ならオフセットを進めずに落ちる(再起動で読み直す)
                t = timing.add("store", t)
                consumer.commit(asynchronous=False)
                t = timing.add("commit", t)
                if result.files:
                    loaded.send(result.files)
                alarms_changed = alarms_changed or bool(result.alarm_ids)
                timing.records += len(batch)
            # 取り込み終えたら、incident-builder にまとめ直しを頼む。まとめ直しは待たない(数分かかると、その間 Kafka を
            # 読めずに consumer group から外される。builder.py)。頼めなければ、次の回にまた頼む
            if alarms_changed and len(polled) < max_batch:
                try:
                    request(pg_dsn)
                    alarms_changed = False
                except Exception as exc:  # noqa: BLE001
                    log.error("could not ask incident-builder: %s", type(exc).__name__)
                timing.add("detect", t)
            timing.maybe_log()
    finally:
        consumer.close()
        loaded.producer.flush(5)


def main() -> None:
    from ..analytics import open_store
    from ..config import Settings
    from ..metrics import serve

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    serve()
    settings = Settings.from_env()
    store = open_store(settings.analytics_url)
    store.ensure_schema()
    run(settings.kafka_bootstrap, store, settings.pg_dsn)
