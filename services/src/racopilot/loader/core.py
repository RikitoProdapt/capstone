"""ra.* の記録を置き場に入れる本体。Kafka を知らない関数だけで書く(テストは束を直接渡す)。

- `ra.usage` `ra.recharge` `ra.finding` `ra.file` `ra.settlement` `ra.log` → 分析用の置き場(ID で重複を除く)
- `ra.alarm` → 業務の置き場の `alarm`(同じ ID は後の値で置き換える。`incident_id` は消さない)
- `ra.log` の `TARIFF_RELEASE` → `tariff_change(kind='config_release')`
- `pipeline_progress` に、流れごとの進み具合を書く

同じ束をもう一度渡しても結果は変わらない(Kafka のオフセットは、入れ終わった後で進めるため、再送がありうる)。
読めない記録は数えて飛ばす。中身はログに出さない。
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

import psycopg
from psycopg.types.json import Jsonb

from ..analytics import AnalyticsStore
from ..analytics.sql_store import to_utc_naive

log = logging.getLogger(__name__)

TOPIC_TABLE = {
    "ra.usage": "usage",
    "ra.recharge": "recharge",
    "ra.finding": "finding",
    "ra.file": "file_event",
    "ra.settlement": "settlement_line",
    "ra.log": "log_event",
}
TOPIC_ALARM = "ra.alarm"
TOPICS = (*TOPIC_TABLE, TOPIC_ALARM)
# 流れ -> (出来事の時刻の列, 届いた時刻の列)
_TIMES = {
    "ra.usage": ("start_time", "arrived_at"), "ra.recharge": ("ts", "arrived_at"),
    "ra.finding": ("event_time", "detected_at"), "ra.file": ("arrived_at", "arrived_at"),
    "ra.settlement": ("arrived_at", "arrived_at"), "ra.log": ("ts", "arrived_at"),
    "ra.alarm": ("last_event_time", "updated_at"),
}


@dataclass(frozen=True)
class Message:
    topic: str
    value: bytes | str | dict[str, Any] | None
    key: str | None = None


@dataclass
class BatchResult:
    received: dict[str, int] = field(default_factory=dict)      # 流れ -> 受け取った件数
    inserted: dict[str, int] = field(default_factory=dict)      # 表 -> 新しく入った件数
    errors: dict[str, int] = field(default_factory=dict)        # 流れ -> 読めなかった件数
    alarm_ids: list[str] = field(default_factory=list)
    tariff_changes: int = 0
    usage_hours: set[datetime] = field(default_factory=set)     # 入った利用記録の start_time の、1時間の区切り

    @property
    def usage_arrived(self) -> bool:
        return self.inserted.get("usage", 0) > 0


def _decode(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if value is None:
        return None
    try:
        out = json.loads(value)
    except (ValueError, UnicodeDecodeError):
        return None
    return out if isinstance(out, dict) else None


def _log_event_id(row: dict[str, Any]) -> str:
    text = json.dumps([row.get("ne_token"), row.get("ts"), row.get("event"), row.get("attrs"), row.get("message")],
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def to_row(topic: str, record: dict[str, Any]) -> dict[str, Any] | None:
    """記録に、表の ID を付ける。必要な項目が無ければ None。"""
    row = dict(record)
    if topic == "ra.file":
        if not row.get("source_file") or not row.get("kind"):
            return None
        row["event_id"] = f"{row['source_file']}:{row['kind']}"
    elif topic == "ra.settlement":
        if not row.get("source_file"):
            return None
        row["line_id"] = f"{row['source_file']}:{row.get('service')}:{row.get('rating_group')}"
    elif topic == "ra.log":
        if not row.get("ts"):
            return None
        row["event_id"] = _log_event_id(row)
        row.setdefault("attrs", {})
    elif topic == "ra.usage":
        if not row.get("record_id") or not row.get("start_time"):
            return None
    elif topic == "ra.recharge":
        if not row.get("recharge_id") or not row.get("ts"):
            return None
    elif topic == "ra.finding":
        if not row.get("finding_id") or not row.get("control") or not row.get("event_time"):
            return None
        row.setdefault("dims", {})
        row.setdefault("detail", {})
    return row


def _aware(value: Any) -> datetime | None:
    naive = to_utc_naive(value)
    return naive.replace(tzinfo=timezone.utc) if naive is not None else None


_ALARM_UPSERT = """
INSERT INTO alarm (alarm_id, side, control, dims, bucket_start, count, amount_over, amount_under, subscribers,
                   first_event_time, last_event_time, first_detected_at, updated_at, status, sample_refs, degree)
VALUES (%(alarm_id)s, %(side)s, %(control)s, %(dims)s, %(bucket_start)s, %(count)s, %(amount_over)s,
        %(amount_under)s, %(subscribers)s, %(first_event_time)s, %(last_event_time)s, %(first_detected_at)s,
        %(updated_at)s, %(status)s, %(sample_refs)s, %(degree)s)
ON CONFLICT (alarm_id) DO UPDATE SET
    side = EXCLUDED.side, control = EXCLUDED.control, dims = EXCLUDED.dims, bucket_start = EXCLUDED.bucket_start,
    count = EXCLUDED.count, amount_over = EXCLUDED.amount_over, amount_under = EXCLUDED.amount_under,
    subscribers = EXCLUDED.subscribers, first_event_time = EXCLUDED.first_event_time,
    last_event_time = EXCLUDED.last_event_time,
    first_detected_at = LEAST(alarm.first_detected_at, EXCLUDED.first_detected_at),
    updated_at = EXCLUDED.updated_at, status = EXCLUDED.status, sample_refs = EXCLUDED.sample_refs,
    degree = EXCLUDED.degree
WHERE alarm.updated_at <= EXCLUDED.updated_at
  AND (alarm.count, alarm.amount_over, alarm.amount_under, alarm.subscribers, alarm.last_event_time,
       alarm.updated_at, alarm.status, alarm.sample_refs, alarm.degree, alarm.dims)
      IS DISTINCT FROM
      (EXCLUDED.count, EXCLUDED.amount_over, EXCLUDED.amount_under, EXCLUDED.subscribers, EXCLUDED.last_event_time,
       EXCLUDED.updated_at, EXCLUDED.status, EXCLUDED.sample_refs, EXCLUDED.degree, EXCLUDED.dims)
"""


def alarm_params(record: dict[str, Any]) -> dict[str, Any] | None:
    try:
        if record["side"] not in ("definite", "degree") or record["status"] not in ("open", "cleared"):
            return None
        return {
            "alarm_id": str(record["alarm_id"]), "side": record["side"], "control": str(record["control"]),
            "dims": Jsonb({k: v for k, v in (record.get("dims") or {}).items() if v is not None}),
            "bucket_start": _aware(record["bucket_start"]), "count": int(record.get("count") or 0),
            "amount_over": float(record.get("amount_over") or 0), "amount_under": float(record.get("amount_under") or 0),
            "subscribers": int(record.get("subscribers") or 0),
            "first_event_time": _aware(record.get("first_event_time")),
            "last_event_time": _aware(record.get("last_event_time")),
            "first_detected_at": _aware(record["first_detected_at"]), "updated_at": _aware(record["updated_at"]),
            "status": record["status"], "sample_refs": Jsonb(list(record.get("sample_refs") or [])[:5]),
            "degree": Jsonb(record["degree"]) if record.get("degree") else None,
        }
    except (KeyError, TypeError, ValueError):
        return None


def tariff_release(row: dict[str, Any]) -> tuple | None:
    """`TARIFF_RELEASE` のログを `tariff_change` の行にする。"""
    attrs = row.get("attrs") or {}
    if row.get("event") != "TARIFF_RELEASE" or not attrs.get("tariff") or attrs.get("config_version") in (None, ""):
        return None
    detail = {k: v for k, v in attrs.items() if k not in ("tariff", "config_version")}
    return (str(attrs["tariff"]), str(attrs["config_version"]), _aware(row["ts"]), row.get("ne_token") or "unknown",
            Jsonb(detail))


def apply_batch(messages: Iterable[Message], store: AnalyticsStore, pg_dsn: str) -> BatchResult:
    """束を置き場に入れる。分析用の置き場 → 業務の置き場 の順。例外が出たら、呼ぶ側はオフセットを進めない。"""
    result = BatchResult()
    rows: dict[str, list[dict[str, Any]]] = {t: [] for t in TOPIC_TABLE}
    alarms: dict[str, dict[str, Any]] = {}
    releases: list[tuple] = []
    times: dict[str, list[datetime | None]] = {}

    def note_time(topic: str, record: dict[str, Any]) -> None:
        event_col, arrived_col = _TIMES[topic]
        slot = times.setdefault(topic, [None, None])
        for i, col in enumerate((event_col, arrived_col)):
            try:
                value = _aware(record.get(col))
            except (TypeError, ValueError):
                value = None
            if value is not None and (slot[i] is None or value > slot[i]):
                slot[i] = value

    for message in messages:
        if message.topic not in TOPICS:
            continue
        result.received[message.topic] = result.received.get(message.topic, 0) + 1
        record = _decode(message.value)
        ok = False
        if record is not None:
            if message.topic == TOPIC_ALARM:
                params = alarm_params(record)
                if params is not None:
                    previous = alarms.get(params["alarm_id"])
                    if previous is None or previous["updated_at"] <= params["updated_at"]:
                        alarms[params["alarm_id"]] = params            # 束の中では後の値が勝つ
                    ok = True
            else:
                try:
                    row = to_row(message.topic, record)
                    if row is not None:
                        _aware(row.get(_TIMES[message.topic][0]))      # 時刻として読めることを確かめる
                        rows[message.topic].append(row)
                        if message.topic == "ra.usage":
                            result.usage_hours.add(_aware(row["start_time"]).replace(minute=0, second=0, microsecond=0))
                        if message.topic == "ra.log":
                            release = tariff_release(row)
                            if release is not None:
                                releases.append(release)
                        ok = True
                except (TypeError, ValueError):
                    ok = False
        if ok:
            note_time(message.topic, record)
        else:
            result.errors[message.topic] = result.errors.get(message.topic, 0) + 1

    for topic, table in TOPIC_TABLE.items():
        if rows[topic]:
            result.inserted[table] = store.insert(table, rows[topic])

    with psycopg.connect(pg_dsn) as conn, conn.cursor() as cur:
        if alarms:      # 1件ずつ往復しない。まとめて送り、実際に変わった行の ID だけ受け取る
            cur.executemany(_ALARM_UPSERT + " RETURNING alarm_id", list(alarms.values()), returning=True)
            while True:
                result.alarm_ids += [r[0] for r in cur.fetchall()]
                if not cur.nextset():
                    break
        for release in releases:
            cur.execute(
                "INSERT INTO tariff_change (tariff_id, kind, version, changed_at, source, detail) "
                "VALUES (%s, 'config_release', %s, %s, %s, %s) ON CONFLICT (tariff_id, kind, version) DO NOTHING",
                release)
            result.tariff_changes += cur.rowcount
        for topic, received in result.received.items():
            new = len(result.alarm_ids) if topic == TOPIC_ALARM else result.inserted.get(TOPIC_TABLE[topic], 0)
            event_time, arrived_at = times.get(topic, [None, None])
            cur.execute(
                "INSERT INTO pipeline_progress (component, last_event_time, last_arrived_at, records, errors, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, now()) ON CONFLICT (component) DO UPDATE SET "
                "last_event_time = GREATEST(pipeline_progress.last_event_time, EXCLUDED.last_event_time), "
                "last_arrived_at = GREATEST(pipeline_progress.last_arrived_at, EXCLUDED.last_arrived_at), "
                "records = pipeline_progress.records + EXCLUDED.records, "
                "errors = pipeline_progress.errors + EXCLUDED.errors, updated_at = now()",
                (f"loader:{topic}", event_time, arrived_at, new, result.errors.get(topic, 0)))
    for topic, count in result.errors.items():
        log.warning("loader: %d unreadable records skipped on %s", count, topic)
    return result


def as_messages(topic: str, records: Sequence[dict[str, Any]]) -> list[Message]:
    """テストとこの PC 用: 記録の並びを束にする。"""
    return [Message(topic, r) for r in records]
