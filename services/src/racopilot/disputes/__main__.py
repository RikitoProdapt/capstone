"""争いのエージェントの判定を回し続ける(masked zone)。原因の確定で並んだ候補の苦情を、本文で判定する。

    uv run python -m racopilot.disputes

要るもの: PG_DSN(PG_HOST など)、OPENAI_API_KEY(または KEY_VAULT_URL)。鍵が無ければ判定せず、候補は判定待ちのまま。
モデルは請求の争いの担当と同じ DISPUTE_AGENT_MODEL(既定 gpt-6-luna。copilot/agents.py)。間隔は DISPUTES_POLL_SECONDS(既定 10)。
"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from racopilot.config import Settings
from racopilot.copilot.agents import dispute_model
from racopilot.copilot.llm import OpenAILLM
from racopilot.disputes.triage import triage

if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log = logging.getLogger("racopilot.disputes")
    settings = Settings.from_env()
    poll = float(os.environ.get("DISPUTES_POLL_SECONDS", "10"))
    llm = OpenAILLM(settings.openai_api_key, model=dispute_model()) if settings.openai_api_key else None
    if llm is None:
        log.warning("LLM の鍵が無い。苦情の候補は判定待ちのまま残す")
    while True:
        if llm is not None:
            try:
                with psycopg.connect(settings.pg_dsn, autocommit=True, row_factory=dict_row) as conn:
                    counts = triage(conn, llm)
                if any(counts.values()):
                    log.info("苦情の判定: %s", counts)
            except psycopg.Error as exc:
                log.warning("苦情の判定を中断した(次の回に続ける): %s", type(exc).__name__)
        time.sleep(poll)
