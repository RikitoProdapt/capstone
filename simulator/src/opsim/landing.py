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


class SftpInbox:
    """別の機械の inbox に SFTP で置く(送り手を別の VM で動かすとき)。置き方は Inbox と同じ: 隠した名前で書き、
    ファイルの時刻を届いた時刻にしてから、本当の名前に付け替える(posix-rename。付け替えは一瞬で、途中は見えない)。

    url は sftp://<user>@<host>:<port>/<inbox の場所>。鍵は key_file(パスワードは使わない)。相手の鍵は
    ~/.ssh/known_hosts で確かめる。
    """

    def __init__(self, url: str, key_file: str):
        from urllib.parse import urlparse

        import paramiko

        u = urlparse(url)
        self.root = u.path.rstrip("/") or "."
        port = u.port or 22
        # 相手の鍵は known_hosts で確かめる(載っていなければつながない)
        known = paramiko.HostKeys(os.path.expanduser("~/.ssh/known_hosts"))
        entry = known.lookup(u.hostname if port == 22 else f"[{u.hostname}]:{port}") or {}
        if "ssh-ed25519" not in entry:
            raise SystemExit(f"{u.hostname}:{port} の鍵が ~/.ssh/known_hosts に無い(ssh-keyscan で載せる)")
        self.transport = paramiko.Transport((u.hostname, port))
        self.transport.use_compression(False)
        self.transport.connect(hostkey=entry["ssh-ed25519"], username=u.username,
                               pkey=paramiko.Ed25519Key.from_private_key_file(os.path.expanduser(key_file)))
        self.sftp = paramiko.SFTPClient.from_transport(self.transport)
        self.made: set[str] = set()
        self.files = 0

    def _mkdirs(self, d: str) -> None:
        if d in self.made:
            return
        path = ""
        for part in d.strip("/").split("/"):
            path += "/" + part
            if path in self.made:
                continue
            try:
                self.sftp.stat(path)
            except FileNotFoundError:
                self.sftp.mkdir(path)
            self.made.add(path)

    def put(self, kind: str, name: str, lines: list[str], when: int, sub: str = "") -> str:
        d = f"{self.root}/{kind}/{sub}" if sub else f"{self.root}/{kind}"
        self._mkdirs(d)
        tmp, final = f"{d}/.{name}.part", f"{d}/{name}"
        with self.sftp.open(tmp, "wb") as f:
            f.set_pipelined(True)
            f.write(("\n".join(lines) + "\n").encode("utf-8"))
        self.sftp.utime(tmp, (when, when))
        self.sftp.posix_rename(tmp, final)
        self.files += 1
        return final

    def close(self) -> None:
        self.sftp.close()
        self.transport.close()


def open_inbox(where: str, key_file: str | None = None):
    """--inbox の値から置き場を開く。sftp:// なら SFTP、それ以外は手元のディレクトリ。"""
    if where.startswith("sftp://"):
        if not key_file:
            raise SystemExit("SFTP の inbox には鍵(--inbox-key)が要る")
        return SftpInbox(where, key_file)
    return Inbox(Path(where))


class ListInbox:
    """試験用。置いたものを手元に貯める。"""

    def __init__(self):
        self.items: list[dict] = []
        self.files = 0

    def put(self, kind: str, name: str, lines: list[str], when: int, sub: str = "") -> None:
        self.items.append({"kind": kind, "name": name, "lines": list(lines), "when": when, "sub": sub})
        self.files += 1
