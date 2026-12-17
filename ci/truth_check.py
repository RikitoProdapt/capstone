"""動いている環境の検知を、正解の表(data/generated/ground_truth.json)と突き合わせる。LLM は呼ばない。

    python3 ci/truth_check.py      # リポジトリの直下で。compose の環境(COMPOSE_PROJECT_NAME、COMPOSE_FILE に従う。
                                   # COMPOSE_FILE が無ければ deploy/compose.yaml。ci/stack_up.sh と同じ)に聞く

- 検査ごとに、開いている finding(open と revised)の件数が、正解の表の件数(各インシデントの expected_controls の合計。
  PARSE_REJECT は生成器が混ぜた壊れた行の数 manifest.json の usage_bad_lines)と一致すること。正解の表に無い検査は 0 件であること。
- 「データが直った」の段2(受け口 → collector → Kafka → Flink → loader を通しても、検査を直接流したときと同じ件数になる)を
  確かめる。インシデントと正解の結び付きは、評価(racopilot.evalset)が見る。

終わりの値: 0 = 一致、1 = 一致しない、2 = 調べられない(正解の表が無い、ストアに聞けない)。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = ("SELECT control, count() FROM ra.finding FINAL WHERE status IN ('open', 'revised') "
         "GROUP BY control FORMAT TabSeparated")


def main() -> int:
    truth_file = ROOT / "data" / "generated" / "ground_truth.json"
    if not truth_file.exists():
        print(f"調べられない: 正解の表が無い({truth_file})", file=sys.stderr)
        return 2
    expected: Counter[str] = Counter()
    for incident in json.loads(truth_file.read_text(encoding="utf-8"))["incidents"]:
        expected.update({c: int(n) for c, n in incident["expected_controls"].items()})
    # インシデントではないが、生成器がわざと混ぜた壊れた行(manifest の usage_bad_lines)は、取り込みが退けて PARSE_REJECT になる
    manifest = truth_file.parent / "manifest.json"
    if manifest.exists():
        bad = int(json.loads(manifest.read_text(encoding="utf-8")).get("counts", {}).get("usage_bad_lines", 0))
        if bad:
            expected["PARSE_REJECT"] += bad

    # 関門では、スタックを起こした段と別の段で流すので、起こした段の環境変数は残っていない
    env = {**os.environ, "COMPOSE_FILE": os.environ.get("COMPOSE_FILE") or "deploy/compose.yaml"}
    out = subprocess.run(["docker", "compose", "exec", "-T", "clickhouse", "clickhouse-client", "-q", QUERY], env=env,
                         cwd=ROOT, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        print(f"調べられない: ストアに聞けない({out.stderr.strip()[-300:]})", file=sys.stderr)
        return 2
    actual = Counter({c: int(n) for c, n in (line.split("\t") for line in out.stdout.splitlines() if line)})

    rows = []
    for control in sorted(expected.keys() | actual.keys()):
        ok = expected[control] == actual[control]
        rows.append((control, expected[control], actual[control], ok))
    print(f"{'検査':24} {'正解':>8} {'検知':>8}")
    for control, e, a, ok in rows:
        print(f"{control:24} {e:8d} {a:8d}  {'一致' if ok else '一致しない'}")
    bad = [r for r in rows if not r[3]]
    print()
    print("一致した" if not bad else f"一致しない検査が {len(bad)} 件")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
