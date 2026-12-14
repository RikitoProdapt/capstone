"""行の書式(取り決め 4.1)。書く側と、自分で読み戻す側。"""

from __future__ import annotations

import re

USAGE_FIELDS = (
    "record_id", "msisdn", "imsi", "imei", "service", "start_time", "quantity", "cell_id",
    "tariff_id", "rated_amount", "rating_group", "partner_id", "gt_incident_id",
)
# 固定長: (名前, 幅, 右詰めか)
FW_H = (("file", 40, False), ("ne_host", 40, False), ("seq", 6, True), ("created_utc", 20, False))
FW_D = (
    ("record_id", 20, False), ("msisdn", 13, False), ("imsi", 15, False), ("imei", 15, False),
    ("service", 7, False), ("start_time", 20, False), ("quantity", 12, True), ("cell_id", 14, False),
    ("tariff_id", 8, False), ("rated_amount", 10, True), ("rating_group", 12, False),
    ("partner_id", 8, False), ("gt_incident_id", 8, False),
)
FW_T = (("file", 40, False), ("record_count", 8, True))
_FW = {"H": FW_H, "D": FW_D, "T": FW_T}


def usage_file_name(label: str, yyyymmdd: str, seq: int, fmt: str) -> str:
    return f"USG_{label}_{yyyymmdd}_{seq:06d}.{'csv' if fmt == 'csv' else 'dat'}"


# ---- CSV


def csv_header(file: str, ne_host: str, seq: int, created_utc: str) -> str:
    return f"#HDR,{file},{ne_host},{seq},{created_utc}"


def csv_record(rec: dict) -> str:
    return ",".join(str(rec.get(k, "") if rec.get(k) is not None else "") for k in USAGE_FIELDS)


def csv_trailer(file: str, count: int) -> str:
    return f"#TRL,{file},{count}"


def parse_csv_line(line: str) -> tuple[str, dict]:
    """→ ("HEADER"|"RECORD"|"TRAILER", 中身)"""
    p = line.rstrip("\r\n").split(",")
    if p[0] == "#HDR":
        if len(p) != 5:
            raise ValueError("bad header")
        return "HEADER", {"file": p[1], "ne_host": p[2], "seq": int(p[3]), "created_utc": p[4]}
    if p[0] == "#TRL":
        if len(p) != 3:
            raise ValueError("bad trailer")
        return "TRAILER", {"file": p[1], "record_count": int(p[2])}
    if len(p) != len(USAGE_FIELDS):
        raise ValueError("bad record")
    return "RECORD", dict(zip(USAGE_FIELDS, p))


# ---- 固定長


def _fw(kind: str, values: dict) -> str:
    out = [kind]
    for name, width, right in _FW[kind]:
        v = values.get(name)
        s = "" if v is None else str(v)
        if len(s) > width:
            raise ValueError(f"{name} が {width} 桁を超える: {s!r}")
        out.append(s.rjust(width) if right else s.ljust(width))
    return "".join(out)


def fw_header(file: str, ne_host: str, seq: int, created_utc: str) -> str:
    return _fw("H", {"file": file, "ne_host": ne_host, "seq": seq, "created_utc": created_utc})


def fw_record(rec: dict) -> str:
    return _fw("D", rec)


def fw_trailer(file: str, count: int) -> str:
    return _fw("T", {"file": file, "record_count": count})


def parse_fw_line(line: str) -> tuple[str, dict]:
    line = line.rstrip("\r\n")
    kind = line[:1]
    if kind not in _FW:
        raise ValueError("bad line type")
    spec = _FW[kind]
    if len(line) != 1 + sum(w for _, w, _ in spec):
        raise ValueError("bad line length")
    pos, out = 1, {}
    for name, width, _ in spec:
        out[name] = line[pos : pos + width].strip()
        pos += width
    if kind == "H":
        out["seq"] = int(out["seq"])
        return "HEADER", out
    if kind == "T":
        out["record_count"] = int(out["record_count"])
        return "TRAILER", out
    return "RECORD", out


def parse_usage_line(line: str, fmt: str) -> tuple[str, dict]:
    return parse_csv_line(line) if fmt == "csv" else parse_fw_line(line)


# ---- ログ

_LOG_RE = re.compile(
    r'^(?P<ts>\S+) host=(?P<host>\S+) ip=(?P<ip>\S+) level=(?P<level>\S+) comp=(?P<comp>\S+) '
    r'event=(?P<event>\S+)(?P<attrs>(?: [A-Za-z_][A-Za-z0-9_]*=\S+)*) msg="(?P<msg>.*)"$'
)


def log_line(ts: str, host: str, ip: str, level: str, comp: str, event: str, attrs: dict, msg: str) -> str:
    kv = "".join(f" {k}={v}" for k, v in attrs.items())
    return f'{ts} host={host} ip={ip} level={level} comp={comp} event={event}{kv} msg="{msg}"'


def parse_log_line(line: str) -> dict:
    m = _LOG_RE.match(line.rstrip("\r\n"))
    if not m:
        raise ValueError("bad log line")
    d = m.groupdict()
    d["attrs"] = dict(kv.split("=", 1) for kv in d["attrs"].split())
    return d


# ---- 精算


def settlement_file_name(partner_id: str, yyyymmdd: str) -> str:
    return f"STL_{partner_id}_{yyyymmdd}.csv"


def parse_settlement_line(line: str) -> tuple[str, dict]:
    p = line.rstrip("\r\n").split(",")
    if p[0] == "#HDR":
        return "HEADER", {"file": p[1], "partner_id": p[2], "usage_date": p[3]}
    if p[0] == "#TRL":
        return "TRAILER", {"file": p[1], "line_count": int(p[2])}
    if len(p) != 6:
        raise ValueError("bad settlement line")
    return "LINE", {
        "partner_id": p[0], "usage_date": p[1], "service": p[2], "rating_group": p[3],
        "record_count": int(p[4]), "settled_amount": p[5],
    }
