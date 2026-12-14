"""程度側の部品(利用記録をファイルごとに数えたもの)を、生の記録から作り直して置き換える。

## 冪等の決まり
- 届け方は「少なくとも1回」。事業者の再送、取り込みの係の再起動、Kafka の流し直しで、同じ記録が何度届いてもよい。
- 書き込みは鍵で置き換えるだけで、足し込みはしない。部品の鍵は (分, 軸, 軸の値, ファイル)。
- 部品はいつでも生の記録から作り直せる。作り直しが余分に走っても、結果は変わらない。

## 作り直し(`rebuild_files`)
1. 対象のファイル: 今回届いた記録のファイルと、その記録と同じ記録 ID を持つ別のファイル(別のファイル名で
   再送されると、記録の持ち主が移るので、元のファイルの部品も変わる)。
2. 記録の持ち主: 同じ記録 ID の行のうち、(届いた時刻, ファイル, 行番号) が最も大きい行。持ち主のファイルの
   部品にだけ数える。生の記録の表の `FINAL`(後で畳む)には頼らず、ここで明示的に1件にする。
3. 版: そのファイルの記録 ID を持つ全部の行の (最も遅い届いた時刻, 異なる (記録 ID, 届いた時刻) の数)。
   中身が変わりうるのは、そのどちらかが増えたときだけなので、版が同じなら中身も同じ。古い版の作り直しが
   遅れて書かれても、新しい版に負ける。
4. 消えた鍵(持ち主が移って、そのファイルに無くなった軸の値)は、同じ版の「消した」印で置き換える。

## 持たないもの
- 課金額と未課金の割合は持たない。1件ごとに確定側が白黒をつける(程度側は確定側で拾えないものだけを見る)。
- 幅(1時間など)は持たない。持つのは1分の細かさまでで、幅は問い合わせる側が決める。

## 届いた時刻(`arrived`)
部品ごとに、その記録が届いた最も遅い時刻を持つ。問い合わせの時に「同じ時点までに届いていた分」だけで
過去と比べるため(まだ届く頃でない装置の分を、今だけ 0 として比べない)。
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

log = logging.getLogger(__name__)

# 軸: おかしい場所を言う単位。値の数が少なく、記録の発生元か利用のされ方を表すもの。
# このほかに、全体('all')の行を必ず持つ(全部が止まった時に、全体が減ったと見えるように)。
USAGE_AXES = ("ne_token", "partner_id", "cell_cluster", "service", "circle")

_FILES_TOUCHING = """
SELECT DISTINCT assumeNotNull(source_file) AS f FROM usage
WHERE record_id IN (SELECT record_id FROM usage WHERE source_file IN {files:Array(String)})
  AND source_file IS NOT NULL
"""

_VERSIONS = """
SELECT ids.f AS f,
       toUInt64(toUnixTimestamp64Milli(max(u.arrived_at))) * 1000000
         + least(uniqExact(u.record_id, u.arrived_at), 999999) AS v
FROM (SELECT DISTINCT record_id, assumeNotNull(source_file) AS f FROM usage
      WHERE source_file IN {files:Array(String)}) AS ids
INNER JOIN usage AS u ON u.record_id = ids.record_id
GROUP BY ids.f
"""


def _build_select() -> str:
    pairs = "('all', ''), " + ", ".join(f"('{axis}', ifNull(r.{i + 1}, ''))" for i, axis in enumerate(USAGE_AXES))
    width = len(USAGE_AXES)
    return f"""
WITH owned AS (
    SELECT record_id,
           argMax(tuple({", ".join(USAGE_AXES)}, sub_token, start_time, quantity, arrived_at, source_file),
                  tuple(arrived_at, ifNull(source_file, ''), ifNull(line_no, 0))) AS r
    FROM usage
    WHERE record_id IN (SELECT record_id FROM usage WHERE source_file IN {{files:Array(String)}})
    GROUP BY record_id
    HAVING r.{width + 5} IN {{files:Array(String)}}
)
SELECT toStartOfMinute(r.{width + 2}) AS minute, kv.1 AS col, kv.2 AS val, assumeNotNull(r.{width + 5}) AS source_file,
       count() AS records,
       sum(r.{width + 3}) AS quantity,
       sum(greatest(dateDiff('millisecond', r.{width + 2}, r.{width + 4}), 0)) / 1000.0 AS lag_seconds,
       max(r.{width + 4}) AS arrived,
       uniqState(ifNull(r.{width + 1}, '')) AS subscribers
FROM owned
ARRAY JOIN [{pairs}] AS kv
GROUP BY minute, col, val, source_file
"""


def rebuild_files(client: Any, files: Iterable[str]) -> dict[str, int]:
    """渡したファイルと、同じ記録 ID を持つファイルの部品を作り直す。返すのは {ファイル: 版}。"""
    files = sorted({f for f in files if f})
    if not files:
        return {}
    touching = [r[0] for r in client.query(_FILES_TOUCHING, parameters={"files": files}).result_rows]
    files = sorted(set(files) | set(touching))
    versions = {r[0]: int(r[1]) for r in client.query(_VERSIONS, parameters={"files": files}).result_rows}
    if not versions:
        return {}
    keys, values = list(versions), [versions[f] for f in versions]
    params = {"files": keys, "vfiles": keys, "vvalues": values}
    version_of = "transform(source_file, {vfiles:Array(String)}, {vvalues:Array(UInt64)}, toUInt64(0))"
    client.command(
        f"INSERT INTO usage_part SELECT minute, col, val, source_file, records, quantity, lag_seconds, arrived, subscribers, "
        f"{version_of} AS version, 0 AS is_deleted FROM ({_build_select()})", parameters=params)
    client.command(
        "INSERT INTO usage_part SELECT minute, col, val, source_file, 0, 0, 0, arrived, arrayReduce('uniqState', emptyArrayString()), "
        f"{version_of} AS v, 1 FROM usage_part FINAL "
        f"WHERE source_file IN {{files:Array(String)}} AND version < {version_of}", parameters=params)
    return versions


def rebuild_all(client: Any, chunk: int = 500) -> int:
    """全部のファイルの部品を作り直す(部品が疑わしいとき、数え方を変えたとき)。返すのはファイルの数。"""
    files = [r[0] for r in client.query(
        "SELECT DISTINCT assumeNotNull(source_file) FROM usage WHERE source_file IS NOT NULL").result_rows]
    for i in range(0, len(files), chunk):
        rebuild_files(client, files[i:i + chunk])
    return len(files)


def check_against_raw(client: Any, start: Any, end: Any) -> list[tuple]:
    """部品を合わせた値と、生の記録から直接数えた値の違いを返す(空なら一致)。軸ごと・件数と量と人数。"""
    pairs = "('all', ''), " + ", ".join(f"('{axis}', ifNull({axis}, ''))" for axis in USAGE_AXES)
    direct = f"""
        SELECT kv.1 AS col, kv.2 AS val, count() AS records, round(sum(quantity), 3) AS quantity,
               uniqExact(ifNull(sub_token, '')) AS subs
        FROM (SELECT * FROM usage FINAL WHERE start_time >= {{a:DateTime64(3)}} AND start_time < {{b:DateTime64(3)}})
        ARRAY JOIN [{pairs}] AS kv GROUP BY col, val"""
    parts = """
        SELECT col, val, sum(records) AS records, round(sum(quantity), 3) AS quantity, uniqMerge(subscribers) AS subs
        FROM usage_part FINAL WHERE minute >= {a:DateTime64(3)} AND minute < {b:DateTime64(3)} GROUP BY col, val"""
    params = {"a": start, "b": end}
    d = {(r[0], r[1]): r[2:] for r in client.query(direct, parameters=params).result_rows}
    p = {(r[0], r[1]): r[2:] for r in client.query(parts, parameters=params).result_rows}
    out = []
    for key in sorted(set(d) | set(p)):
        a, b = d.get(key), p.get(key)
        if a is None or b is None or a[0] != b[0] or abs(a[1] - b[1]) > 1e-6 or a[2] and abs(a[2] - b[2]) / a[2] > 0.05:
            out.append((key, a, b))
    return out
