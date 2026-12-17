"""検知(マスク済みの側)の確定側の続き。アラームをまとめる、原因の順位、影響。

- きっかけはアラームの到着だけ。`on_alarms_changed` はアラームが増えたか変わったときに、loader が呼ぶ。
  時計で起こす処理は無い。
- 程度側(ふだんと違うものを過去と比べて並べる)は `racopilot.degree`。アラームを自動では作らない。
  表を見た人か見張りのエージェントが判断する。
- 評価専用の `gt_incident_id` は読まない(このパッケージが読む表のどこにも無い)。
- LLM は使わない。

`pg` は、業務のストアの DSN、接続プール、開いた接続のどれでもよい。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..analytics import AnalyticsStore
from .bundling import bundle
from .causes import rank_causes
from .impact import incident_impact

__all__ = ["on_alarms_changed", "bundle", "rank_causes", "incident_impact"]


def on_alarms_changed(store: AnalyticsStore | None, pg: Any, *, now: datetime | None = None,
                      cache: dict[str, Any] | None = None) -> list[str]:
    """アラームが増えたか変わった。インシデントをまとめ直し、原因の順位と影響を書く。"""
    return bundle(pg, store, now=now, cache=cache)
