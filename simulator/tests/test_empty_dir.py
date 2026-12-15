"""データを作り直すとき、受け取る側に入れ物ごと渡しているディレクトリ(landing/ref など)を、消さずに空にする。"""
from opsim.generate import _empty


def test_empty_keeps_the_directory_itself(tmp_path):
    ref = tmp_path / "landing" / "ref"
    (ref / "old").mkdir(parents=True)
    (ref / "cells.csv").write_text("x", encoding="utf-8")
    (ref / "old" / "a.csv").write_text("y", encoding="utf-8")
    inode = ref.stat().st_ino
    _empty(ref)
    assert ref.is_dir() and ref.stat().st_ino == inode and list(ref.iterdir()) == []
    _empty(tmp_path / "missing")          # 無ければ何もしない
