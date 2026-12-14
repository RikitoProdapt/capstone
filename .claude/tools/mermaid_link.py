"""Mermaid のソース(.mmd)から、Mermaid Live Editor の表示専用リンクを作る。

    python .claude/tools/mermaid_link.py 図1.mmd 図2.mmd

1ファイルにつき「名前<TAB>URL」を1行出す。図の中身は URL の # 以降に入るので、開くだけならサーバーには送られない。
使い方は CLAUDE.md の「図の見せ方」。
"""
import base64
import json
import sys
import zlib
from pathlib import Path


def link(code: str) -> str:
    state = {"code": code, "mermaid": json.dumps({"theme": "default"}), "autoSync": True, "updateDiagram": True,
             "panZoom": True, "rough": False}
    packed = base64.urlsafe_b64encode(zlib.compress(json.dumps(state).encode("utf-8"), 9)).decode().rstrip("=")
    return f"https://mermaid.live/view#pako:{packed}"


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    for arg in argv:
        path = Path(arg)
        print(f"{path.stem}\t{link(path.read_text(encoding='utf-8'))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
