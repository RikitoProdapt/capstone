"""進み具合の数字を Prometheus に出す口(`GET /metrics`)。取りに来るのは compose の prometheus(`deploy/observe/prometheus.yml`)。

数字は件数と時間だけで、記録の中身は出さない。数字の定義は使う側のモジュール(collector、loader)に置く。
ポートは `METRICS_PORT`(既定 9464)。0 なら開かない。
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)


def serve() -> None:
    port = int(os.environ.get("METRICS_PORT", "9464"))
    if port == 0:
        return
    from prometheus_client import start_http_server

    start_http_server(port)
    log.info("metrics: :%d/metrics で数字を出す", port)
