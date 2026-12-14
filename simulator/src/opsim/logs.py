"""ログの材料: 紛れ込む資格情報、料金設定のリリースの履歴、ふだんの雑音の行。"""

from __future__ import annotations

import random
import string

from .common import DAY, ts
from .formats import log_line
from .incidents import Plan
from .world import DOMAIN, World

_ALNUM = string.ascii_letters + string.digits


def build_secrets(rng: random.Random) -> dict[str, list[str]]:
    """ログに紛れ込む資格情報。マスクの試験で「下流に出ないこと」を確かめる値。"""
    tok = lambda n, alphabet=_ALNUM: "".join(rng.choice(alphabet) for _ in range(n))  # noqa: E731
    b64 = _ALNUM + "-_"
    return {
        "api_keys": ["AK" + tok(30) for _ in range(10)],
        "passwords": [tok(rng.randint(10, 14)) + rng.choice("!#%+") + tok(3) for _ in range(8)],
        "bearer_tokens": [f"eyJ{tok(20, b64)}.eyJ{tok(44, b64)}.{tok(32, b64)}" for _ in range(6)],
        "secrets": ["sk_" + tok(28) for _ in range(5)],
        "tokens": ["st-" + tok(24) for _ in range(5)],
    }


def build_releases(world: World, ctx: Plan, rng: random.Random) -> list[dict]:
    """料金設定の版の履歴。期間の前の版、期間中の通常のリリース(料金は同じ)、そして問題のリリース。"""
    rels = []
    for t in world.tariffs:
        rels.append(
            {
                "tariff_id": t.tariff_id, "config_version": t.config_version,
                "released_at": ctx.win_start - rng.randint(15, 200) * DAY + rng.randrange(DAY),
                "released_by": f"u_relops_{rng.randint(1, 9):02d}", "change_ref": f"CR-{rng.randint(10000, 99999)}",
                "note": "baseline", "rates": dict(t.rates), "zero_rated": list(t.zero_rated),
            }
        )
    others = [t for t in world.tariffs if t.tariff_id != ctx.tariff_id]
    days = sorted(rng.sample(range(0, 10), 5)) + sorted(rng.sample(range(10, 14), 2))
    for t, d in zip(rng.sample(others, len(days)), days):
        rels.append(
            {
                "tariff_id": t.tariff_id, "config_version": t.config_version + 1,
                "released_at": ctx.win_start + d * DAY + rng.randrange(3 * 3600, 12 * 3600),
                "released_by": f"u_relops_{rng.randint(1, 9):02d}", "change_ref": f"CR-{rng.randint(10000, 99999)}",
                "note": rng.choice(["validity text update", "pack description update", "channel mapping update"]),
                "rates": dict(t.rates), "zero_rated": list(t.zero_rated),
            }
        )
    bad = world.tariff_by_id[ctx.tariff_id]
    rels.append(
        {
            "tariff_id": bad.tariff_id, "config_version": bad.config_version + 1, "released_at": ctx.t1,
            "released_by": f"u_relops_{rng.randint(1, 9):02d}", "change_ref": f"CR-{rng.randint(10000, 99999)}",
            "note": "roaming zone table refresh", "rates": dict(ctx.bad_rates), "zero_rated": list(bad.zero_rated),
        }
    )
    rels.sort(key=lambda r: (r["released_at"], r["tariff_id"]))
    return rels


class Noise:
    """ふだんのログの行(心拍、キュー、ディスク、再接続、残高照会の遅れ、資格情報の混ざった行など)。

    IP、ホスト名、加入者番号、セル、資格情報が混ざる。データセットの作成と、生きた送出(`opsim.live`)の両方が使う。
    """

    def __init__(self, world: World, secrets: dict, subscribers=None):
        self.charging = [x for x in world.elements if x.kind == "charging"]
        self.cfg = next(x for x in world.elements if x.kind == "config-release")
        self.mediation = [e for e in world.elements if e.fmt]
        self.subs = world.subscribers if subscribers is None else subscribers
        self.cells = world.cells
        self.hosts = [e.host for e in world.elements] + [
            f"sftp-01.del.{DOMAIN}", f"kyc-db-02.mum.{DOMAIN}", f"bill-arch-01.blr.{DOMAIN}"
        ]
        self.ips = world.peer_ips
        self.all_ne = world.elements
        self.secrets = secrets

    def line(self, rng: random.Random, t: int) -> str:
        charging, cfg, mediation, subs, cells = self.charging, self.cfg, self.mediation, self.subs, self.cells
        hosts, ips, all_ne, secrets = self.hosts, self.ips, self.all_ne, self.secrets
        out: list[str] = []

        def add(_t: int, ne, level: str, comp: str, event: str, attrs: dict, msg: str) -> None:
            out.append(log_line(ts(_t), ne.host, ne.ip, level, comp, event, attrs, msg))

        k = rng.random()
        if k < 0.30:
            ne = rng.choice(all_ne)
            add(t, ne, "INFO", "charging" if ne in charging or ne is cfg else "mediation", "HEARTBEAT",
                {"uptime_s": rng.randint(1000, 4_000_000)}, "alive")
        elif k < 0.42:
            ne = rng.choice(mediation)
            add(t, ne, "INFO", "mediation", "QUEUE_DEPTH", {"depth": rng.randint(0, 900)}, "input queue sampled")
        elif k < 0.52:
            ne = rng.choice(all_ne)
            add(t, ne, "WARN" if rng.random() < 0.2 else "INFO", "mediation" if ne.fmt else "charging", "DISK_USAGE",
                {"mount": "/var/spool", "used_pct": rng.randint(31, 93)}, "disk usage sampled")
        elif k < 0.62:
            ne = rng.choice(mediation)
            add(t, ne, "WARN", "mediation", "UPSTREAM_RECONNECT", {"peer": rng.choice(ips), "attempt": rng.randint(1, 4)},
                f"connection to {rng.choice(hosts)} reset, reconnecting from {ne.ip}")
        elif k < 0.72:
            ne = rng.choice(charging)
            s = rng.choice(subs)
            add(t, ne, "WARN", "charging", "BALANCE_QUERY_TIMEOUT", {"msisdn": s.msisdn, "elapsed_ms": rng.randint(800, 5000)},
                f"balance query for subscriber {s.msisdn} timed out, client {rng.choice(ips)}")
        elif k < 0.80:
            ne = rng.choice(mediation)
            c = rng.choice(cells)
            add(t, ne, "WARN", "mediation", "CELL_LOOKUP_MISS", {"cell": c.cell_id},
                "cell not found in site table, record enriched with default site")
        elif k < 0.86:
            ne = rng.choice(charging)
            add(t, ne, "INFO", "charging", "DB_SLOW_QUERY", {"elapsed_ms": rng.randint(300, 4000)},
                f"slow query on {rng.choice(hosts)} (balance_ledger)")
        elif k < 0.90:
            ne = rng.choice(mediation)
            add(t, ne, "INFO", "mediation", "SFTP_PUSH", {"peer": rng.choice(ips)},
                f"sftp push to sftp-01.del.{DOMAIN} user=medsvc password={rng.choice(secrets['passwords'])} ok")
        elif k < 0.935:
            ne = rng.choice(charging)
            add(t, ne, "DEBUG", "charging", "API_CALL", {"path": "/v2/rating/quote", "status": rng.choice([200, 200, 200, 401, 503])},
                f"upstream call with api_key={rng.choice(secrets['api_keys'])} from {rng.choice(ips)}")
        elif k < 0.965:
            ne = rng.choice(charging + [cfg])
            add(t, ne, "DEBUG", "charging", "HTTP_TRACE", {"method": "POST"},
                f"request headers: Authorization: Bearer {rng.choice(secrets['bearer_tokens'])} X-Forwarded-For: {rng.choice(ips)}")
        elif k < 0.985:
            ne = rng.choice(mediation)
            add(t, ne, "INFO", "mediation", "VAULT_FETCH", {"key_id": f"k{rng.randint(1, 40)}"},
                f"fetched signing material secret={rng.choice(secrets['secrets'])} for partner export")
        else:
            ne = rng.choice(charging)
            s = rng.choice(subs)
            add(t, ne, "INFO", "charging", "SELFCARE_SESSION", {"channel": "app"},
                f"session opened token={rng.choice(secrets['tokens'])} for {s.msisdn} from {rng.choice(ips)}")
        return out[0]
