"""程度側のキャッシュのリフレッシュを回す: `python -m racopilot.degree.refresh`。

loader とは別のプロセス。間隔は `DEGREE_REFRESH_SECONDS`(既定 60 秒)。キャッシュがどれだけ遅れて新しく
なってよいかで決める値で、検知の線ではない。失敗しても次の回で同じ区切りをやり直す(`cache.refresh`)。
"""
from __future__ import annotations

import logging
import os
import time

log = logging.getLogger(__name__)


def main() -> None:
    from ..analytics import open_store
    from ..config import Settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    interval = float(os.environ.get("DEGREE_REFRESH_SECONDS", "60"))
    store = open_store(Settings.from_env().analytics_url)
    store.ensure_schema()
    if store.degree_ensure_current():      # キャッシュの作りが古ければ消した。作り直し、次の見回りで全部数え直す
        store.ensure_schema()
    while True:
        started = time.monotonic()
        try:
            out = store.degree_refresh()
            log.info("程度側のキャッシュ: 区切り %d 個を作り直した(%.1f 秒)", out["buckets"], time.monotonic() - started)
        except Exception:
            log.exception("程度側のキャッシュの見回りに失敗した(次の回でやり直す)")
        time.sleep(max(0.0, interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
