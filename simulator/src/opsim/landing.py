"""受け取る側の inbox(SFTP の inbox に当たる場所)に、ファイルを置く。

通信会社の中継の仕組みは、利用記録のファイルを閉じたら、受け取る側の inbox に置く。相手先は精算のファイルを置く。
置き方は SFTP のふつうの作法に合わせる: 隠した名前(`.<名前>.part`)で書き終えてから、本当の名前に付け替える。
付け替えた時が「届いた」時で、ファイルの時刻(mtime)がその時刻になる。受け取る側(`racopilot.collector`)は、
隠した名前のファイルは拾わない。

    <inbox>/usage/<装置>/USG_….csv | .dat
    <inbox>/settlement/STL_<相手先>_<利用日>.csv
"""

from __future__ import annotations

import os
from pathlib import Path


class Inbox:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.files = 0

    def put(self, kind: str, name: str, lines: list[str], when: int, sub: str = "") -> Path:
        """kind は usage か settlement。when は届いた時刻(ファイルの時刻にする)。"""
        d = self.root / kind / sub if sub else self.root / kind
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{name}.part"
        tmp.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        os.utime(tmp, (when, when))
        final = d / name
        os.replace(tmp, final)
        self.files += 1
        return final


class ListInbox:
    """試験用。置いたものを手元に貯める。"""

    def __init__(self):
        self.items: list[dict] = []
        self.files = 0

    def put(self, kind: str, name: str, lines: list[str], when: int, sub: str = "") -> None:
        self.items.append({"kind": kind, "name": name, "lines": list(lines), "when": when, "sub": sub})
        self.files += 1
