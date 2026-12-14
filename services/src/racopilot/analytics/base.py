"""分析用の置き場の口。ClickHouse(本体)と DuckDB(この PC 用の代役)が同じ口を実装する。

表と列は docs/contracts.md 5章の記録と同じ。挿入は ID で重複を除く。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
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

# 程度側で切るカラム(設定。増やせる)
SLICE_COLUMNS: tuple[str, ...] = (
    "service", "rating_group", "circle", "cell_cluster", "tariff_id", "ne_token", "partner_id", "format",
)
MEASURES: tuple[str, ...] = ("count", "quantity", "amount", "lag")


@dataclass(frozen=True)
class SliceValue:
    """1つのカラムの1つの値について、いまと過去の各日の同じ時刻帯の値。"""
    value: str
    now: float
    history: tuple[float, ...]      # 過去の日ごと。古い順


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

    # --- 程度側 ---
    @abstractmethod
    def latest_usage_time(self) -> datetime | None: ...

    @abstractmethod
    def slice_values(self, measure: str, column: str, window_end: datetime, window_hours: float,
                     path: Sequence[tuple[str, str]] = ()) -> list[SliceValue]:
        """path(カラム=値 の絞り込み)の中で、column の値ごとに measure を出す。
        now は (window_end - window_hours, window_end]、history は過去の各日の同じ時刻帯。"""

    @abstractmethod
    def slice_total(self, measure: str, window_end: datetime, window_hours: float,
                    path: Sequence[tuple[str, str]] = ()) -> SliceValue: ...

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

    def first_arrival(self, scopes: Iterable[Scope]) -> datetime | None:
        """finding が指す記録(利用記録、チャージ、精算の行、ファイル)のうち、最も早く届いたものの `arrived_at`。"""
        return None

    @abstractmethod
    def affected_subscribers(self, scopes: Iterable[Scope]) -> list[Row]:
        """[{sub_token, circle, amount_over, amount_under, findings}] 取りすぎの大きい順"""

    @abstractmethod
    def usage_summary(self, start: datetime, end: datetime, group_by: Sequence[str],
                      path: Sequence[tuple[str, str]] = ()) -> list[Row]:
        """集計だけを返す(LLM に明細を渡さないため)。[{<group_by…>, count, quantity, amount, subscribers}]"""

    # --- 以下は追加(既定の実装つき。既存の呼び出しは変わらない) ---
    def close(self) -> None:
        """接続を閉じる。"""

    def count(self, table: str) -> int:
        """重複を畳んだ後の行数。"""
        raise NotImplementedError

    def log_events(self, event: str, start: datetime, end: datetime) -> list[Row]:
        """ログの出来事(start <= ts <= end)。原因の根拠に使う。"""
        raise NotImplementedError
