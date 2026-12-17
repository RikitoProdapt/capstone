"""正解の表を読み、システムのインシデントと結ぶ。

正解のインシデントの「場所」(`dims`。平文)を、取り決め 3 の規則でトークンにして、システムのインシデントの
`signature`(列と値の組)と比べる。結び方はデータの中身に依らない1つの規則:

    システムのインシデントの signature の組が、どれも正解の場所と食い違わず、そのうち1つ以上が「狭い」列
    (circle・service・format のような広い列でない)なら、そのインシデントは正解のインシデントのもの。

1つの正解に、システムのインシデントが複数結び付いてよい(装置ごとに割れる、など)。影響額はその合計で比べる。
どれにも結び付かない正解は「見逃し」。知らない種類の `dims` の項目は比べない(落ちない)。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from racopilot.masking import Masker

# 正解の dims の項目 -> システムの signature の列。値が一覧の項目は、どれか1つに合えばよい
_COLUMN = {"tariff_id": "tariff_id", "rating_group": "rating_group", "partner_id": "partner_id",
           "cell_cluster": "cell_cluster", "ne_host": "ne_token", "ne_hosts": "ne_token", "service": "service",
           "services": "service", "circles": "circle", "circle": "circle", "format": "format"}
_HOSTS = {"ne_host", "ne_hosts"}
BROAD = {"circle", "service", "format"}


@dataclass
class TruthIncident:
    gt_id: str
    cause: str                          # root_cause_class
    summary: str
    window: dict[str, str]
    place: dict[str, set[str]]          # signature の列 -> 認める値(トークン)
    expected_over: float
    expected_under: float
    affected: list[str]                 # 平文の番号(評価の側だけが持つ)
    over_by: dict[str, float] = field(default_factory=dict)   # 平文の番号 -> その加入者の取りすぎの額(取りすぎの正解だけ)
    # 届かなかった記録(仲介で消えたなど)の額。システムには数えられず、見積もりしか出せない分
    unarrived: float = 0.0
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def expected_total(self) -> float:
        return round(self.expected_over + self.expected_under, 2)

    @property
    def expected_arrived(self) -> float:
        """届いた記録から数えられる分の額(全体から、届かなかった記録の額を除く)。"""
        return round(self.expected_total - self.unarrived, 2)


@dataclass
class Truth:
    incidents: list[TruthIncident]
    complaints: dict[str, Any]
    window: dict[str, str]
    sensitive: dict[str, Any]


def load(data_dir: Path, masker: Masker) -> Truth:
    gt = json.loads((data_dir / "generated" / "ground_truth.json").read_text(encoding="utf-8"))
    sensitive_path = data_dir / "generated" / "seeded_sensitive.json"
    sensitive = json.loads(sensitive_path.read_text(encoding="utf-8")) if sensitive_path.exists() else {}
    out = []
    for i in gt["incidents"]:
        place: dict[str, set[str]] = {}
        for key, value in (i.get("dims") or {}).items():
            column = _COLUMN.get(key)
            if column is None:
                continue
            values = value if isinstance(value, list) else [value]
            if key in _HOSTS:
                values = [masker.host(v) for v in values]
            place.setdefault(column, set()).update(str(v) for v in values)
        out.append(TruthIncident(
            gt_id=i["gt_incident_id"], cause=i["root_cause_class"], summary=i.get("summary", ""),
            window=i.get("window", {}), place=place, expected_over=float(i.get("expected_over_amount") or 0),
            expected_under=float(i.get("expected_under_amount") or 0), affected=list(i.get("affected_msisdns") or []),
            over_by={str(k): float(v) for k, v in (i.get("over_by_msisdn") or {}).items()},
            unarrived=round(sum(float(d.get("expected_amount") or 0)
                                for d in (i.get("detail") or {}).get("dropped_records") or []), 2), raw=i))
    return Truth(out, gt.get("complaints") or {}, gt.get("window") or {}, sensitive)


def belongs(signature: list[dict[str, str]], place: dict[str, set[str]]) -> bool:
    if not signature:
        return False
    narrow = False
    for pair in signature:
        column, value = pair.get("column"), str(pair.get("value"))
        allowed = place.get(column)
        if allowed is None or value not in allowed:
            return False
        narrow = narrow or column not in BROAD
    return narrow


def match(truth: Truth, incidents: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """正解の ID -> 結び付いたシステムのインシデント(影響の大きい順)。`merged` と `cleared` は除く。"""
    live = [i for i in incidents if i.get("status") not in ("merged", "cleared")]
    out = {}
    for t in truth.incidents:
        hits = [i for i in live if belongs(i.get("signature") or [], t.place)]
        out[t.gt_id] = sorted(hits, key=lambda i: -impact_total(i))
    return out


def impact_total(incident: dict[str, Any]) -> float:
    imp = incident.get("impact") or {}
    return round(float(imp.get("amount_over") or 0) + float(imp.get("amount_under") or 0), 2)


def unarrived_estimate(incident: dict[str, Any]) -> float:
    """インシデントの影響額のうち、届かなかった記録の分として見積もった額(自社の装置で消えた件数 × 1 件あたりの額)。"""
    est = (incident.get("impact") or {}).get("estimate") or {}
    return round(sum(float(e.get("amount") or 0) for e in est.get("elements") or []), 2)
