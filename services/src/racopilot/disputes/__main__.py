"""dispute-triage-agentを回し続ける(masked zone)。
- 確定のあとに届いた苦情を、原因の確定したインシデントの候補に足す(苦情の数が変わったときだけ)。
- 候補の苦情を、本文で判定する。

    uv run python -m racopilot.disputes

要るもの: PG_DSN(PG_HOST など)、ANALYTICS_URL(影響を受けた加入者を引く)、OPENAI_API_KEY(または KEY_VAULT_URL)。鍵が無ければ判定せず、候補は判定待ちのまま。
モデルは請求の問い合わせの担当と同じ INQUIRY_AGENT_MODEL(既定 gpt-6-luna。copilot/agents.py)。間隔は DISPUTES_POLL_SECONDS(既定 10)。
"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from racopilot.analytics import open_store
from racopilot.config import Settings
from racopilot.copilot.agents import inquiry_model
from racopilot.copilot.llm import OpenAILLM
from racopilot.disputes.links import link_later_complaints
from racopilot.disputes.triage import triage


def _complaints(conn) -> int:
    return conn.execute("SELECT count(*) AS n FROM document WHERE kind = 'complaint'").fetchone()["n"]


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log = logging.getLogger("racopilot.disputes")
    settings = Settings.from_env()
    analytics = open_store(settings.analytics_url)
    poll = float(os.environ.get("DISPUTES_POLL_SECONDS", "10"))
    llm = OpenAILLM(settings.openai_api_key, model=inquiry_model()) if settings.openai_api_key else None
    if llm is None:
        log.warning("LLM の鍵が無い。苦情の候補は判定待ちのまま残す")
    seen_complaints = -1
    while True:
        try:
            with psycopg.connect(settings.pg_dsn, autocommit=True, row_factory=dict_row) as conn:
                count = _complaints(conn)
                if count != seen_complaints:
                    with conn.transaction():
                        added = link_later_complaints(conn, analytics)
                    seen_complaints = count
                    if added:
                        log.info("確定のあとに届いた苦情を候補に足した: %d", added)
                if llm is not None:
                    counts = triage(conn, llm)
                    if any(counts.values()):
                        log.info("苦情の判定: %s", counts)
        except psycopg.Error as exc:
            log.warning("苦情の処理を中断した(次の回に続ける): %s", type(exc).__name__)
        time.sleep(poll)
