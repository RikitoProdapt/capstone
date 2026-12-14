"""インシデントから、影響を数える範囲(Scope)を作る。

範囲の決め方は detector と同じもの(`racopilot.detector.impact.scopes_of`)を使う。
インシデントの画面に出る影響と、一括の是正の対象が、同じ数え方になる。
"""
from __future__ import annotations

from racopilot.analytics.base import Scope
from racopilot.detector.impact import scopes_of


def incident_scopes(conn, incident_id: str) -> list[Scope]:
    """アラーム1つにつき1つの範囲。"""
    rows = conn.execute(
        """SELECT control, dims, bucket_start FROM alarm
           WHERE incident_id = %s ORDER BY bucket_start, alarm_id""",
        (incident_id,)).fetchall()
    return scopes_of(rows)
