"""1つのプロセスで動かす(ローカル用)。API、loader、detector が、同じ DuckDB の置き場を共有する。

DuckDB のファイルに書けるのは1つのプロセスだけ。loader(書く)と API(読む)を別々のプロセスで起こすと、
後から開いた側が失敗する。ここでは置き場を1回だけ開き、同じものを次の3つに渡す。

- API(`racopilot.api.app:create_app`)。uvicorn がこのプロセスの中で動かす
- loader(`racopilot.loader`)。別のスレッドで Kafka の `ra.*` を読み、置き場に入れる
- detector(`racopilot.detector`)。loader が、記録を入れ終わったあとに同じスレッドから呼ぶ

executor は `create_app` の既定のとおり(保管庫と OCS_URL があれば、同じプロセスの中で動く)。
ClickHouse を使う構成では置き場を複数のプロセスから開けるので、部品ごとに起動してよい
(`python -m racopilot.api`、`python -m racopilot.loader`)。

    uv run python -m racopilot.local

環境変数: `racopilot.config.Settings` と `docs/api.md` 9章のものに加えて、
`LOCAL_LOADER=0` で loader を止める(API だけを動かし、置き場は読むだけにする)。
"""
from __future__ import annotations

import logging
import os
import threading
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import FastAPI

from racopilot.config import Settings

log = logging.getLogger("racopilot.local")
LoaderFn = Callable[[Any, str, threading.Event], None]
RESTART_DELAY_S = 5.0


def kafka_loader(settings: Settings) -> LoaderFn:
    """Kafka から読む loader。検知は loader の既定の呼び出し(`default_hooks`)で動く。"""
    def run(store: Any, pg_dsn: str, stop: threading.Event) -> None:
        from racopilot.loader import kafka_loop
        kafka_loop.run(settings.kafka_bootstrap, store, pg_dsn, stop=stop)
    return run


class LoaderThread:
    """loader を別のスレッドで回す。落ちたら、間を置いて起こし直す(オフセットは進めていないので読み直しになる)。"""

    def __init__(self, loader: LoaderFn, store: Any, pg_dsn: str, restart_delay: float = RESTART_DELAY_S):
        self._loader, self._store, self._pg_dsn, self._delay = loader, store, pg_dsn, restart_delay
        self.stop_event = threading.Event()
        self.restarts = 0
        self._thread = threading.Thread(target=self._run, daemon=True, name="local-loader")

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        self.stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self._loader(self._store, self._pg_dsn, self.stop_event)
                return                                   # loader が自分で終わった(stop が立った)
            except Exception as exc:  # noqa: BLE001 例外の文には記録の中身が入りうるので、種類だけを書く
                self.restarts += 1
                log.error("loader が止まった。%s 秒後に起こし直す: %s", self._delay, type(exc).__name__)
                self.stop_event.wait(self._delay)


def build(settings: Settings, *, loader: LoaderFn | None | bool = True, analytics: Any = None,
          **app_kwargs: Any) -> FastAPI:
    """置き場を1つ開き、API と loader に渡す。返すのは FastAPI のアプリ(起動と停止は lifespan が面倒を見る)。

    `loader`: True なら Kafka の loader。関数を渡せばそれを回す。None / False なら loader なし。
    `app_kwargs` は `create_app` にそのまま渡す(search、vault、llm、executor など)。
    """
    from racopilot.analytics import open_store
    from racopilot.api.app import create_app

    owned = analytics is None
    if analytics is None:
        analytics = open_store(settings.analytics_url)
        analytics.ensure_schema()
    api = create_app(settings, analytics=analytics, **app_kwargs)
    loader_fn = kafka_loader(settings) if loader is True else (loader or None)
    runner = LoaderThread(loader_fn, analytics, settings.pg_dsn) if loader_fn else None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with api.router.lifespan_context(api):
            if runner is not None:
                runner.start()
            try:
                yield
            finally:
                if runner is not None:
                    runner.stop()
        if owned and hasattr(analytics, "close"):     # loader と API が止まってから閉じる
            analytics.close()

    root = FastAPI(title="racopilot local", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    root.state.api = api
    root.state.deps = api.state.deps
    root.state.loader = runner
    root.mount("/", api)
    return root


def build_from_env() -> FastAPI:
    return build(Settings.from_env(), loader=os.environ.get("LOCAL_LOADER", "1") != "0")


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run("racopilot.local:build_from_env", factory=True, host=os.environ.get("API_HOST", "127.0.0.1"),
                port=int(os.environ.get("API_PORT", "8080")), access_log=False)
