"""ログの材料: 紛れ込む資格情報と、料金設定のリリースの履歴(ふだんの雑音の行は送り手 simulator/engine が作る)。"""

from __future__ import annotations

import random
import string

from .common import DAY
from .incidents import Plan
from .world import World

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
