"""検知の試験に使う、作り物の利用記録。乱数は使わない(毎回同じ)。

装置4台、サービス3つ、タリフ3つ、cell_cluster は装置ごとに2つ。どの組み合わせにも同じ比率で流れる。
過去6日分の同じ時刻帯は、日ごとに ±3% だけ量が違う(ふだんの範囲)。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

T = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
NES = {"NE_A": ("CIRCLE01", "csv"), "NE_B": ("CIRCLE02", "csv"), "NE_C": ("CIRCLE02", "fw"), "NE_D": ("CIRCLE03", "fw")}
# service, rating_group, 1時間あたりの件数, 量, 金額
MIX = [("data", "default", 60, 2048, 0.50), ("data", "zr-social", 40, 4096, 0.0),
       ("voice", "local", 50, 120, 1.00), ("sms", "sms", 30, 1, 0.10)]
TARIFFS = ("T1", "T2", "T3")
FACTORS = (0.97, 1.03, 0.98, 1.02, 0.99, 1.01)          # 6日前 … 昨日
PER_WINDOW = sum(m[2] for m in MIX) * len(TARIFFS) * 2 * len(NES)      # 4320


# 通信量が全体の 2% ほどしかない小さな装置(全体の合計では見えないずれの試験に使う)
SMALL = {"NE_S": ("CIRCLE03", "csv", 0.1)}


def window(end: datetime, factor: float = 1.0, tag: str = "w", keep=None, lag_seconds: int = 30,
           minutes: int = 60, extra: dict | None = None) -> list[dict]:
    """(end − minutes, end] の利用記録。`keep(ne, service, rating_group, tariff, cluster)` は残す割合(既定 1)。"""
    rows = []
    elements = {ne: (circle, fmt, 1.0) for ne, (circle, fmt) in NES.items()} | (extra or {})
    for ne, (circle, fmt, scale) in elements.items():
        for cluster in (f"C-{ne[-1]}1", f"C-{ne[-1]}2"):
            for tariff in TARIFFS:
                for service, group, per_hour, quantity, amount in MIX:
                    share = keep(ne, service, group, tariff, cluster) if keep else 1.0
                    n = round(per_hour * scale * minutes / 60 * factor * share)
                    for j in range(n):
                        start = end - timedelta(seconds=(j + 0.5) * minutes * 60 / n)
                        start = start.replace(microsecond=0)
                        key = f"{tag}-{ne}-{cluster}-{tariff}-{group}-{j}"
                        rows.append(dict(
                            record_id=key, sub_token=f"98XX-{circle}-SUB_{ne[-1]}{tariff}{j % 20:09d}",
                            imsi_token="IMSI_X", imei_token="IMEI_X", circle=circle, service=service,
                            rating_group=group, unit="KB", start_time=start, quantity=quantity, cell_token="CELL_X",
                            cell_cluster=cluster, tariff_id=tariff, rated_amount=amount, partner_id=None,
                            ne_token=ne, source_file=f"USG_{ne}_{tag}.csv", file_seq=1, line_no=j, format=fmt,
                            arrived_at=start + timedelta(seconds=lag_seconds)))
    return rows


def history(end: datetime = T, extra: dict | None = None) -> list[dict]:
    """過去6日分の同じ時刻帯と、その前の慣らしの1件(最も古い窓がまるごとデータの範囲に入るように)。"""
    rows = []
    for days_ago, factor in zip(range(6, 0, -1), FACTORS):
        rows += window(end - timedelta(days=days_ago), factor, tag=f"d{days_ago}", extra=extra)
    warmup = window(end - timedelta(days=6, hours=3), 1.0, tag="warm")[:1]
    return warmup + rows


def lose_data_on(ne: str, share: float = 0.1):
    """装置 `ne` の data の記録が、`share` の割合しか届かない。"""
    return lambda n, service, group, tariff, cluster: share if (n == ne and service == "data") else 1.0
