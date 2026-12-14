"""秘密の検査。git が追跡しているファイルに、鍵・トークン・パスワードらしいものが無いかを見る。

外部のツールを入れずに回せるよう、自前の規則で見る。見つけた値そのものは表示しない(場所と種類だけ)。
`ci/secrets_allow.txt` に「パス:規則名」を書いた組は除く(試験用の値など。理由を横に書くこと)。
"""
from __future__ import annotations

import math
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,}")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("dsn-with-password", re.compile(r"\b[a-z][a-z0-9+]*://[^\s:/@'\"{}$<>]+:[^\s@'\"{}$<>*]{6,}@[^\s'\"]+")),
    ("assigned-secret", re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*['\"]([^'\"\s]{12,})['\"]")),
]
SKIP_SUFFIX = {".png", ".pdf", ".jar", ".lock", ".ico", ".woff2", ".gz", ".zip"}
SKIP_NAMES = {"package-lock.json", "uv.lock"}


def entropy(text: str) -> float:
    counts = {c: text.count(c) for c in set(text)}
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def allowed() -> set[str]:
    path = ROOT / "ci" / "secrets_allow.txt"
    if not path.exists():
        return set()
    return {line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.split("#", 1)[0].strip()}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    allow, hits = allowed(), []
    for name in filter(None, files):
        path = ROOT / name
        if path.suffix.lower() in SKIP_SUFFIX or path.name in SKIP_NAMES or not path.is_file():
            continue
        if path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for rule, pattern in RULES:
                m = pattern.search(line)
                if not m:
                    continue
                if rule == "assigned-secret" and entropy(m.group(1)) < 3.5:
                    continue          # "change-me-please" のような、でたらめでない文字列は見逃す
                if f"{name}:{rule}" in allow:
                    continue
                hits.append((name, lineno, rule))
    for name, lineno, rule in hits:
        print(f"{name}:{lineno}: {rule}")
    print(f"調べたファイル {len([f for f in files if f])} 件、見つかったもの {len(hits)} 件")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
