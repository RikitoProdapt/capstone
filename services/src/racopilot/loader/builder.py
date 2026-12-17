"""incident-builder: アラームをインシデントにまとめる、ただ1つのプロセス。

まとめ直しは開いているアラーム全部を相手にするので、1 回が数分かかることがある(2026-12-16 の VM で、6,500 件の
アラームに 6 分)。store-loader の読むループの中で動かすと、その間 Kafka を読めず、`max.poll.interval.ms`(5 分)を
超えて consumer group から外される。ほかの store-loader もロックを待って同じように外れ、取り込みが止まる。
そこで、まとめ直しは store-loader から切り離し、このプロセスだけが動かす。

store-loader は、取り込み終えてアラームが変わっていたら、PostgreSQL の `NOTIFY incident_builder` で知らせるだけで、
待たない。このプロセスは `LISTEN` で知らせを受け、まとめ直す。まとめ直している間に届いた知らせは、終わったあとに
1 回にまとめて受ける(何度知らされても、次の 1 回で最新のアラームを全部まとめる)。起動したときは、知らせを
取りこぼしていてもよいように、1 回まとめる。
"""
from __future__ import annotations

import logging
import threading

from ..analytics import AnalyticsStore
from .kafka_loop import Detection, Hook, default_hook

log = logging.getLogger(__name__)
CHANNEL = "incident_builder"


def request(pg_dsn: str) -> None:
    """まとめ直しを頼む(store-loader から)。届かなくても、次にアラームが変わったときにまた頼む。"""
    import psycopg

    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        conn.execute(f"NOTIFY {CHANNEL}")


def serve(store: AnalyticsStore, pg_dsn: str, *, on_alarms: Hook | None = None,
          stop: threading.Event | None = None, wait_s: float = 5.0) -> None:
    import psycopg

    stop = stop or threading.Event()
    if on_alarms is None:
        # 前回のまとめ直しの計算を覚えておき、変わっていないインシデントは計算し直さない(bundling.bundle の cache)
        hook, cache = default_hook(), {}
        on_alarms = lambda store_, pg: hook(store_, pg, cache=cache)
    detection = Detection(store, pg_dsn, on_alarms)
    detection.alarms = True                     # 起動したら 1 回まとめる
    with psycopg.connect(pg_dsn, autocommit=True) as listen:
        listen.execute(f"LISTEN {CHANNEL}")
        while not stop.is_set():
            if detection.due(caught_up=True):
                detection.run()
                log.info("incident-builder: %.1fs", detection.last_seconds)
            # 次の知らせを待つ(落ちたあとのやり直しの時刻を見るため、待つのは長くても wait_s)。溜まっている知らせは全部受ける
            for _ in listen.notifies(timeout=wait_s, stop_after=1):
                detection.alarms = True
            for _ in listen.notifies(timeout=0):
                pass


def main() -> None:
    from ..analytics import open_store
    from ..config import Settings
    from ..metrics import serve as serve_metrics

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    serve_metrics()
    settings = Settings.from_env()
    store = open_store(settings.analytics_url)
    serve(store, settings.pg_dsn)


if __name__ == "__main__":
    main()
