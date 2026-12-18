"""分析用のストアのインターフェース。ClickHouse の実装(clickhouse_store.py)がこれを満たす。

表と列は docs/reference/contracts.md 5章の記録と同じ。挿入は ID で重複を除く。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable, Sequence

Row = dict[str, Any]

# 表 -> 重複を除く ID の列
TABLES: dict[str, str] = {
    "usage": "record_id",
    "recharge": "recharge_id",
    "finding": "finding_id",
    "file_event": "event_id",        # source_file + kind
    "settlement_line": "line_id",    # source_file + service + rating_group
    "log_event": "event_id",         # ne_token + ts + event + ハッシュ
}

# 利用記録の集計(usage_summary)で切れるカラム
SLICE_COLUMNS: tuple[str, ...] = (
    "service", "rating_group", "circle", "cell_cluster", "tariff_id", "ne_token", "partner_id", "format",
)


@dataclass(frozen=True)
class Scope:
    """影響を数える範囲。control と dims の一致、時刻の範囲。"""
    controls: tuple[str, ...]
    dims: dict[str, str]
    start: datetime
    end: datetime


class AnalyticsStore(ABC):
    @abstractmethod
    def ensure_schema(self) -> None: ...

    @abstractmethod
    def insert(self, table: str, rows: Sequence[Row]) -> int:
        """行を入れる。同じ ID が既にあれば入れない(または後で1件に畳まれる)。入れた件数を返す。"""

    @abstractmethod
    def latest_usage_time(self) -> datetime | None: ...

    # --- 明細 ---
    @abstractmethod
    def usage_for_subscriber(self, sub_token: str, start: datetime, end: datetime) -> list[Row]: ...

    @abstractmethod
    def recharges_for_subscriber(self, sub_token: str, start: datetime, end: datetime) -> list[Row]: ...

    @abstractmethod
    def findings_for_subscriber(self, sub_token: str, start: datetime, end: datetime) -> list[Row]: ...

    @abstractmethod
    def subscriber_circle(self, sub_token: str) -> str | None: ...

    # --- 影響 ---
    @abstractmethod
    def impact(self, scopes: Iterable[Scope], *, records_only: bool = False) -> Row:
        """{subscribers, amount_over, amount_under, findings, by_circle: [{circle, subscribers, amount_over, amount_under}]}

        `records_only`: 記録1件ずつを指す finding だけを数える(精算の行のように、記録をまとめて指す finding を除く)。
        """

    def line_findings(self, scopes: Iterable[Scope]) -> list[Row]:
        """記録をまとめて指す finding(精算の行)。[{ref_id, partner_id, service, rating_group, day, delta, detail}]"""
        return []

    def record_sums(self, scopes: Iterable[Scope]) -> list[Row]:
        """記録1件ずつを指す finding の金額を、精算の行と同じ切り口で足したもの。
        [{partner_id, service, rating_group, day, amount_over, amount_under, findings}]"""
        return []

    def loss_findings(self, scopes: Iterable[Scope]) -> list[Row]:
        """自社の装置で届かなかった記録を指す finding(相手先の分は除く)。[{control, ne_token, source_file, event_time, detail}]"""
        return []

    def ne_rates(self, ne_tokens: Sequence[str], start: datetime, end: datetime) -> list[Row]:
        """装置ごとの、`[start, end)` の課金された記録の数と額(起きた時刻の時、UTC ごと)と、締めの行が言う件数。
        [{ne_token, files, declared_records, by_hour: {時: {rated_records, rated_amount}}}]"""
        return []

    def first_arrival(self, scopes: Iterable[Scope]) -> datetime | None:
        """finding が指す記録(利用記録、チャージ、精算の行、ファイル)のうち、最も早く届いたものの `arrived_at`。"""
        return None

    @abstractmethod
    def affected_subscribers(self, scopes: Iterable[Scope]) -> list[Row]:
        """[{sub_token, circle, amount_over, amount_under, findings}] 取りすぎの大きい順"""

    def affected_page(self, scopes: Iterable[Scope], after: str | None, limit: int, *,
                      by_amount: bool = False, after_amount: Decimal | None = None) -> list[Row]:
        """影響を受けた加入者を `after` の次から `limit` 人。形は `affected_subscribers` と同じ。

        既定はトークンの順。全員を書き出すための読み方で、読む間に額が変わっても抜けも重なりも出さない。
        `by_amount` は取りすぎの大きい順(同じ額はトークンの順)で、画面で大きい人から見るための読み方。
        続きは最後の人の `(after_amount, after)` から。読む間に額が変わった人は、抜けるか重なることがある。
        """
        raise NotImplementedError

    @abstractmethod
    def usage_summary(self, start: datetime, end: datetime, group_by: Sequence[str],
                      path: Sequence[tuple[str, str]] = ()) -> list[Row]:
        """集計だけを返す(LLM に明細を渡さないため)。[{<group_by…>, count, quantity, amount, subscribers}]"""

    # --- 以下は追加(既定の実装つき。既存の呼び出しは変わらない) ---
    def usage_counts(self, start: datetime, end: datetime, group_by: Sequence[str]) -> list[Row]:
        """件数だけの集計。[{<group_by…>, count}]。加入者の数などを数えないぶん軽い。"""
        return [{**{c: r[c] for c in group_by}, "count": r["count"]} for r in self.usage_summary(start, end, group_by)]

    def close(self) -> None:
        """接続を閉じる。"""

    def count(self, table: str) -> int:
        """重複を畳んだ後の行数。"""
        raise NotImplementedError

    def log_events(self, event: str, start: datetime, end: datetime) -> list[Row]:
        """ログの出来事(start <= ts <= end)。原因の根拠に使う。"""
        raise NotImplementedError
