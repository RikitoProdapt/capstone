"""API を起動する。アクセスログは自前のもの(クエリ文字列を出さない)を使うので、uvicorn のものは切る。"""
from __future__ import annotations

import logging
import os

import uvicorn

if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run("racopilot.api.app:create_app_from_env", factory=True, host=os.environ.get("API_HOST", "127.0.0.1"),
                port=int(os.environ.get("API_PORT", "8080")), access_log=False)
