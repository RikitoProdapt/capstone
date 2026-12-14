"""プリペイドのチャージ。残高の通し計算は送り手(`opsim.live`)が、利用と同じ時刻の流れの中でする。

次が厳密に成り立つ(金額は整数のパイサで計算する):
  balance_before + amount == balance_after
  次のチャージの balance_before == 前のチャージの balance_after − その間の rated_amount の合計
"""

from __future__ import annotations

from dataclasses import dataclass

from .world import Subscriber

DENOMS = [1900, 2900, 4900, 7900, 9900, 14900, 19900, 23900, 29900, 39900, 49900, 59900]


@dataclass
class Recharge:
    sub: Subscriber
    time: int
    channel: str
    amount: int
    before: int
    after: int
    rid: str = ""
