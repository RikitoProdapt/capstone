"""程度側のキャッシュ: 利用記録を (起きた時刻の区切り, 届いた時刻の区切り, 軸, 軸の値) ごとに数えたもの。

表を開くたびに生の記録を数え直さないためのもの。元は生の記録(`usage`)で、キャッシュはいつでも生の記録から作り直せる。

## 冪等の決まり
- 届け方は「少なくとも1回」。事業者の再送、loader の再起動、Kafka の流し直しで、同じ記録が何度入ってもよい。
- 作り直しは区切りごと: その区切りに起きた記録を、生の記録から同じ ID を1件に畳んで(`FINAL`)数え直し、置き換える。
  足し込みはしない。同じ ID は同じ記録の再送で、起きた時刻も同じ(取り決め 5.1)なので、必ず同じ区切りに入り、
  そこで1件に畳まれる。生の記録は「起きた時刻, ID」で並べてあるので、区切りの範囲だけを読む。
- 置き換えは版で決まる。版は作り直しを始めた時刻(ClickHouse の時計)で、後に始めた作り直しが勝つ。数え直した結果に
  無くなったキーは、同じ版の「消した」マーカーで置き換える。読む側は `FINAL` で読む。

## どの区切りを作り直すか(リフレッシュ、`refresh`)
生の記録の `loaded_at`(ストアに入った時刻。ClickHouse が付ける)が、前回のリフレッシュの時刻より後の行の区切りを作り直す。
入れ直した行も入った時刻は新しいので拾える。入った時刻が前回のリフレッシュの直前で、リフレッシュの後に読めるようになった行を
取りこぼさないように、`OVERLAP` だけ戻って見る(戻りすぎても、同じ値で置き換えるだけ)。
リフレッシュは取り込みとは別に回す(`python -m racopilot.degree.refresh`)。取り込みは生の記録を入れるだけで、リフレッシュが
遅れても失敗しても止まらない。リフレッシュは、失敗すれば前回の時刻のままなので、次の回で同じ区切りをやり直す。

## 区切りの幅
`BUCKET_SECONDS`。届いた後に見える細かさ(起き始めた時刻など)と、表を開く時に足す行の数の釣り合いで決める値。
変えたら `rebuild_all` で全部作り直す(キャッシュは生の記録から決まるので、それで済む)。

## 持たないもの
課金額と未課金の割合は持たない。1件ごとに確定側が白黒をつける(程度側は確定側で拾えないものだけを見る)。
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

log = logging.getLogger(__name__)

BUCKET_SECONDS = 60
OVERLAP = timedelta(minutes=1)
CHUNK = 60                  # 1つの文で作り直す区切りの数の上限(読む量を抑える)

# 軸: おかしい場所を言う単位。値の数が少なく、記録の発生元か利用のされ方を表すもの。
# このほかに、全体('all')の行を必ず持つ(全部が止まった時に、全体が減ったと見えるように)。
AXES = ("ne_token", "partner_id", "cell_cluster", "service", "circle")
# 加入者の人数を持つ軸と、数え方。人数の状態は、値の多い軸(装置、セルの集まり)で持つとキャッシュの大半を占める。
# 装置やセルの集まりの止まり・遅れ・急な増減は件数・量・遅れで見え、少数の加入者が使い込む不正も、量が跳ねた場所が
# 上位に出る。その場所の人数は、調べる時に生の記録から数える。人数を持たない軸では、表に人数を出さない(0 と読まれ
# ないように)。数え方は HyperLogLog(uniqHLL12): 1行の状態が数 KB で頭打ちになる。誤差は 2% ほどで、過去と比べる
# 物差しには足りる。本番の密度(毎秒 2 万件)で測ると、人数の状態は 1日 約0.4GB(uniq のままだと 約6GB、
# 全部の軸で uniq だと 約15GB)。数え方を変えたら、キャッシュを作り直す(`ensure_current`)。
SUBSCRIBERS = "AggregateFunction(uniqHLL12, String)"
COUNTED = ("all", "partner_id", "service", "circle")
_MARK = "usage_bucket"


def _bucket(expr: str) -> str:
    return f"toDateTime(toStartOfInterval({expr}, INTERVAL {BUCKET_SECONDS} SECOND), 'UTC')"


def _lit(t: datetime) -> str:
    return f"toDateTime64('{t.astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}', 3, 'UTC')"


def _dt(t: datetime) -> str:
    return f"toDateTime('{t.astimezone(UTC):%Y-%m-%d %H:%M:%S}', 'UTC')"


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _ranges(buckets: Sequence[datetime]) -> list[tuple[datetime, datetime]]:
    """続いている区切りを1つの範囲にまとめる。"""
    step = timedelta(seconds=BUCKET_SECONDS)
    out: list[tuple[datetime, datetime]] = []
    for b in sorted(buckets):
        if out and out[-1][1] == b:
            out[-1] = (out[-1][0], b + step)
        else:
            out.append((b, b + step))
    return out


def _server_now(client: Any) -> datetime:
    return _utc(client.query("SELECT now64(3, 'UTC')").result_rows[0][0])


def rebuild(client: Any, buckets: Iterable[datetime], version: int | None = None) -> int:
    """渡した区切りを、生の記録から数え直して置き換える。返すのは作り直した区切りの数。"""
    todo = sorted({_utc(b) for b in buckets})
    if not todo:
        return 0
    if version is None:
        version = int(_server_now(client).timestamp() * 1000)
    pairs = "('all', ''), " + ", ".join(f"('{a}', ifNull({a}, ''))" for a in AXES)
    for i in range(0, len(todo), CHUNK):
        part = todo[i:i + CHUNK]
        within = " OR ".join(f"(start_time >= {_lit(a)} AND start_time < {_lit(b)})" for a, b in _ranges(part))
        listed = ", ".join(_dt(b) for b in part)
        client.command(f"""
            INSERT INTO usage_bucket (bucket, arrived_bucket, col, val, records, quantity, lag_seconds, subscribers,
                                      version, is_deleted)
            SELECT {_bucket('start_time')} AS b, {_bucket('arrived_at')} AS ab, kv.1, kv.2, count(), sum(quantity),
                   sum(greatest(dateDiff('millisecond', start_time, arrived_at), 0)) / 1000.0,
                   uniqHLL12StateIf(ifNull(sub_token, ''), kv.1 IN ({", ".join(f"'{a}'" for a in COUNTED)})), {version}, 0
            FROM (SELECT start_time, arrived_at, quantity, sub_token, {", ".join(AXES)} FROM usage FINAL WHERE {within})
            ARRAY JOIN [{pairs}] AS kv
            GROUP BY b, ab, kv.1, kv.2""")
        client.command(f"""
            INSERT INTO usage_bucket (bucket, arrived_bucket, col, val, records, quantity, lag_seconds, subscribers,
                                      version, is_deleted)
            SELECT bucket, arrived_bucket, col, val, 0, 0, 0, arrayReduce('uniqHLL12State', emptyArrayString()), {version}, 1
            FROM usage_bucket FINAL WHERE bucket IN ({listed}) AND version < {version}""")
    return len(todo)


def ensure_current(client: Any) -> bool:
    """キャッシュの表の作り(人数の数え方)が今のコードと違えば、表を消し、見回りの印も消す。消したら True。
    呼んだ側は、表を作り直し(`ensure_schema`)、次の見回りで全部の区切りを生の記録から数え直す。"""
    rows = client.query(f"SELECT type FROM system.columns WHERE database = currentDatabase() "
                        f"AND table = '{_MARK}' AND name = 'subscribers'").result_rows
    if not rows or rows[0][0] == SUBSCRIBERS:
        return False
    log.warning("程度側のキャッシュの作りが古い(%s)。消して、全部を数え直す", rows[0][0])
    client.command(f"DROP TABLE {_MARK} SYNC")
    client.command(f"DELETE FROM degree_mark WHERE name = '{_MARK}'")
    return True


def refresh(client: Any) -> dict[str, Any]:
    """リフレッシュ: 前回のリフレッシュより後にストアに入った行の区切りを作り直す。"""
    started = _server_now(client)
    rows = client.query(f"SELECT at FROM degree_mark FINAL WHERE name = '{_MARK}'").result_rows
    since = _utc(rows[0][0]) - OVERLAP if rows else None
    where = f"WHERE loaded_at >= {_lit(since)}" if since else ""
    buckets = [_utc(r[0]) for r in client.query(f"SELECT DISTINCT {_bucket('start_time')} FROM usage {where}").result_rows]
    count = rebuild(client, buckets, version=int(started.timestamp() * 1000))
    client.insert("degree_mark", [[_MARK, started]], column_names=["name", "at"])
    return {"started": started, "since": since, "buckets": count}


def rebuild_all(client: Any) -> int:
    """全部の区切りを作り直す(区切りの幅や数え方を変えたとき、キャッシュが疑わしいとき)。"""
    buckets = [_utc(r[0]) for r in client.query(f"SELECT DISTINCT {_bucket('start_time')} FROM usage").result_rows]
    return rebuild(client, buckets)


def check_against_raw(client: Any, start: datetime, end: datetime) -> list[tuple]:
    """キャッシュを合わせた値と、生の記録から直接数えた値の違いを返す(空なら一致)。軸ごと・件数と量と人数
    (人数は `COUNTED` の軸だけ)。
    範囲の端は区切りに合わせて渡す。"""
    pairs = "('all', ''), " + ", ".join(f"('{a}', ifNull({a}, ''))" for a in AXES)
    direct = f"""
        SELECT kv.1 AS col, kv.2 AS val, count() AS records, round(sum(quantity), 3) AS quantity,
               if(col IN ({", ".join(f"'{a}'" for a in COUNTED)}), uniqExact(ifNull(sub_token, '')), 0) AS subs
        FROM (SELECT * FROM usage FINAL WHERE start_time >= {_lit(start)} AND start_time < {_lit(end)})
        ARRAY JOIN [{pairs}] AS kv GROUP BY col, val"""
    cached = f"""
        SELECT col, val, sum(records) AS records, round(sum(quantity), 3) AS quantity, uniqHLL12Merge(subscribers) AS subs
        FROM usage_bucket FINAL WHERE bucket >= {_lit(start)} AND bucket < {_lit(end)} GROUP BY col, val"""
    d = {(r[0], r[1]): r[2:] for r in client.query(direct).result_rows}
    c = {(r[0], r[1]): r[2:] for r in client.query(cached).result_rows}
    out = []
    for key in sorted(set(d) | set(c)):
        a, b = d.get(key), c.get(key)
        if a is None or b is None or a[0] != b[0] or abs(a[1] - b[1]) > 1e-6 or a[2] and abs(a[2] - b[2]) / a[2] > 0.05:
            out.append((key, a, b))
    return out
