"""検知(マスク済みの側)。順位表、場所の特定、アラームをまとめる、原因の順位、影響。

- きっかけは記録の到着だけ。`on_usage_arrived` は利用記録が置き場に入ったとき、`on_alarms_changed` は
  アラームが増えたか変わったときに、loader が呼ぶ。時計で起こす処理は無い。
- 評価専用の `gt_incident_id` は読まない(このパッケージが読む表のどこにも無い)。
- LLM は使わない。

`pg` は、業務の置き場の DSN、接続プール、開いた接続のどれでもよい。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from ..analytics import AnalyticsStore
from .bundling import bundle
from .causes import rank_causes
from .impact import incident_impact
from .ranking import drill, evaluate, locate

__all__ = ["on_usage_arrived", "on_alarms_changed", "bundle", "evaluate", "locate", "drill", "rank_causes", "incident_impact"]


def on_usage_arrived(store: AnalyticsStore, pg: Any, *, now: datetime | None = None,
                     touched: Iterable[datetime] | None = None) -> dict[str, Any]:
    """利用記録が届いた。順位表を書き換え、場所を特定し、程度側のアラームを更新する。
    アラームが変わったら、続けてインシデントをまとめ直す。

    `touched`: 今回入った利用記録の `start_time`(loader が渡す)。遅れて届いた過去の分は、その時間帯を評価し直す。"""
    result = evaluate(store, pg, now=now, touched=touched)
    result["incidents"] = bundle(pg, store, now=now) if result["changed"] else []
    return result


def on_alarms_changed(store: AnalyticsStore | None, pg: Any, *, now: datetime | None = None) -> list[str]:
    """アラームが増えたか変わった。インシデントをまとめ直し、原因の順位と影響を書く。"""
    return bundle(pg, store, now=now)
