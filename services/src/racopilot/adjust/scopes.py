"""インシデントから、影響を数える範囲(Scope)を作る。

範囲の決め方は detector と同じもの(`racopilot.detector.impact.scopes_of`)を使う。
インシデントの画面に出る影響と、一括の是正の対象が、同じ数え方になる。
"""
from __future__ import annotations

from racopilot.analytics.base import Scope
from racopilot.detector.impact import scopes_of


def incident_scopes(conn, incident_id: str) -> list[Scope]:
    """確定側のアラーム1つにつき1つの範囲。程度側(VOLUME_SHIFT)は検査結果を持たないので入らない。"""
    rows = conn.execute(
        """SELECT side, control, dims, bucket_start FROM alarm
           WHERE incident_id = %s AND side = 'definite' ORDER BY bucket_start, alarm_id""",
        (incident_id,)).fetchall()
    return scopes_of(rows)
