"""リリースの関門。build から staging に上げてよいかを、3つの関門で決める。

    python ci/gates.py                 # 全部の関門を回し、全部通った時だけ staging に上げる
    python ci/gates.py --only security # 1つの関門だけ回す(上げない)
    python ci/gates.py --quick         # 遅い結合テストを省く(上げない。手元で形を確かめる用)

- 関門は functional → security → ai_quality の順に回す。1つでも落ちたら、そこで「上げない」と決める
  (残りの関門も回して、何が落ちるかを全部見せる)。
- 「上げる」とは、`releases/staging/<コミット>.json` を書くこと。このファイルが無いコミットは staging に出さない。
  コンテナの構成では、このファイルがあるコミットだけをビルドして起動する(`.github/workflows/release.yml`)。
- 実行の記録は `evidence/ci/<実行ID>/` に残す(検査ごとのログと、まとめの summary.json)。
- 作業ツリーに未コミットの変更がある時は、関門が通っても上げない(何を検査したかが定まらないため)。

GitHub Actions でも、この PC でも、同じこのファイルを回す。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MVN = ROOT / ".tools" / "apache-maven-3.9.16" / "bin" / ("mvn.cmd" if os.name == "nt" else "mvn")


@dataclass
class Check:
    name: str
    cwd: str
    cmd: list[str]
    slow: bool = False          # --quick で省く
    minimum: str = ""           # 課題文のどの最低条件にあたるか


@dataclass
class Result:
    gate: str
    name: str
    status: str                 # passed / failed / skipped
    seconds: float
    log: str
    minimum: str = ""


@dataclass
class Summary:
    run_id: str
    commit: str
    dirty: bool
    started_at: str
    results: list[Result] = field(default_factory=list)
    gates: dict[str, str] = field(default_factory=dict)
    promoted: bool = False
    reason: str = ""


def mvn() -> str:
    return str(MVN) if MVN.exists() else "mvn"


def uv(*args: str) -> list[str]:
    return ["uv", "run", *args]


GATES: dict[str, list[Check]] = {
    # 課題文: 料金の突き合わせ、アラームのまとめ、影響の計算、調整の流れの、単体と結合のテスト
    "functional": [
        Check("pipeline (rating reconciliation, controls, intake)", "pipeline", [mvn(), "-q", "-B", "test"],
              slow=True, minimum="rating reconciliation"),
        Check("detector (locate, bundle, causes, impact)", "services",
              uv("pytest", "-q", "tests", "-k", "data_detector or data_analytics or data_loader"),
              minimum="alarm correlation, impact calculation"),
        Check("adjustment workflow", "services", uv("pytest", "-q", "tests/api_adjust_test.py"),
              slow=True, minimum="adjustment workflow"),
        Check("copilot and API", "services", uv("pytest", "-q", "tests/api_copilot_test.py", "tests/api_local_test.py"),
              slow=True),
        Check("operator stand-ins", "simulator", uv("pytest", "-q"), slow=True),
        Check("console (types and unit tests)", "console", ["npm", "run", "-s", "typecheck"]),
        Check("console tests", "console", ["npm", "run", "-s", "test"]),
    ],
    # 課題文: 静的解析、依存と秘密の検査、加入者データの漏れ試験、権限の否定テスト
    "security": [
        # 基準(ci/bandit-baseline.json)は、1件ずつ読んで問題なしと確かめた指摘の控え。そこに無い指摘が出たら落ちる。
        Check("static analysis (python)", ".", ["uvx", "bandit", "-q", "-r", "services/src", "simulator/src", "ci",
                                                "-c", "ci/bandit.yaml", "-b", "ci/bandit-baseline.json"],
              minimum="static analysis"),
        Check("dependency scan (python services)", "services",
              ["uvx", "pip-audit", "--strict", "--disable-pip", "--no-deps", "-r", str(ROOT / "ci" / ".cache" / "services.txt")],
              minimum="dependency scan"),
        Check("dependency scan (console)", "console", ["npm", "audit", "--omit=dev", "--audit-level=high"],
              minimum="dependency scan"),
        Check("secrets scan", ".", [sys.executable, "ci/secrets_scan.py"], minimum="secrets scan"),
        Check("leakage: three sinks (prompts, index, logs)", "services",
              uv("pytest", "-q", "tests", "-k", "leak"), minimum="subscriber data leakage tests"),
        Check("leakage: intake output", "pipeline",
              [mvn(), "-q", "-B", "test", "-pl", "intake,masking", "-am"], slow=True,
              minimum="subscriber data leakage tests"),
        Check("access control negative tests", "services", uv("pytest", "-q", "tests/api_auth_test.py",
                                                              "tests/api_vault_test.py"),
              minimum="access control negative tests"),
    ],
    # 課題文: 原因の正解率、影響の見積もりの誤差、請求の説明の正しさの、ラベル付きの集合に対するしきい値
    "ai_quality": [
        Check("labelled set: root cause, impact error, bill explanation", "services",
              uv("python", "-m", "racopilot.evalset", "--gate"), minimum="AI quality thresholds"),
    ],
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()


def prepare(log_dir: Path) -> None:
    """依存の検査に渡す一覧を、ロックファイルから作る(入れ直さない)。"""
    cache = ROOT / "ci" / ".cache"
    cache.mkdir(exist_ok=True)
    out = subprocess.run(["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes", "--extra", "embed"],
                         cwd=ROOT / "services", capture_output=True, text=True, check=False)
    (cache / "services.txt").write_text(out.stdout, encoding="utf-8")
    (log_dir / "prepare.log").write_text(out.stderr, encoding="utf-8")


def run_check(gate: str, check: Check, log_dir: Path, quick: bool) -> Result:
    log = log_dir / f"{gate}--{''.join(c if c.isalnum() else '-' for c in check.name)[:60]}.log"
    if quick and check.slow:
        log.write_text("skipped (--quick)\n", encoding="utf-8")
        return Result(gate, check.name, "skipped", 0.0, log.name, check.minimum)
    exe = shutil.which(check.cmd[0]) or check.cmd[0]
    started = time.monotonic()
    env = {**os.environ, "PYTHONUTF8": "1", "CI": "1"}
    with log.open("w", encoding="utf-8", errors="replace") as fh:
        fh.write(f"$ {' '.join(check.cmd)}   (cwd: {check.cwd})\n\n")
        fh.flush()
        try:
            code = subprocess.run([exe, *check.cmd[1:]], cwd=ROOT / check.cwd, stdout=fh, stderr=subprocess.STDOUT,
                                  env=env, check=False).returncode
        except OSError as exc:
            fh.write(f"\n起動できなかった: {type(exc).__name__}\n")
            code = 127
        fh.write(f"\nexit {code}\n")
    return Result(gate, check.name, "passed" if code == 0 else "failed", round(time.monotonic() - started, 1),
                  log.name, check.minimum)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", choices=list(GATES), help="1つの関門だけ回す(上げない)")
    ap.add_argument("--quick", action="store_true", help="遅い検査を省く(上げない)")
    ap.add_argument("--label", default="", help="実行の記録に付ける名前(例: blocked-security)")
    args = ap.parse_args()

    commit = git("rev-parse", "HEAD") or "unknown"
    dirty = bool(git("status", "--porcelain"))
    now = datetime.now(timezone.utc)
    run_id = now.strftime("%Y%m%dT%H%M%SZ") + "-" + commit[:8] + (f"-{args.label}" if args.label else "")
    log_dir = ROOT / "evidence" / "ci" / run_id
    log_dir.mkdir(parents=True, exist_ok=True)
    summary = Summary(run_id, commit, dirty, now.isoformat(timespec="seconds"))
    prepare(log_dir)

    for gate, checks in GATES.items():
        if args.only and gate != args.only:
            continue
        print(f"== {gate}")
        for check in checks:
            result = run_check(gate, check, log_dir, args.quick)
            summary.results.append(result)
            print(f"   {result.status:8} {result.seconds:7.1f}s  {check.name}")
        statuses = [r.status for r in summary.results if r.gate == gate]
        summary.gates[gate] = ("failed" if "failed" in statuses else
                               "incomplete" if "skipped" in statuses else "passed")

    failed = [g for g, s in summary.gates.items() if s == "failed"]
    if failed:
        summary.reason = "関門が落ちた: " + ", ".join(failed)
    elif args.only or args.quick or any(s != "passed" for s in summary.gates.values()) or len(summary.gates) < len(GATES):
        summary.reason = "全部の関門を回していない(--only / --quick)"
    elif dirty:
        summary.reason = "未コミットの変更がある"
    else:
        summary.promoted = True
        summary.reason = "全部の関門が通った"
        target = ROOT / "releases" / "staging"
        target.mkdir(parents=True, exist_ok=True)
        (target / f"{commit}.json").write_text(json.dumps(
            {"commit": commit, "promoted_at": now.isoformat(timespec="seconds"), "run_id": run_id,
             "gates": summary.gates}, indent=2), encoding="utf-8")

    (log_dir / "summary.json").write_text(json.dumps(asdict(summary), indent=2, ensure_ascii=False), encoding="utf-8")
    print()
    print(("PROMOTED to staging: " if summary.promoted else "BLOCKED: ") + summary.reason)
    print(f"記録: evidence/ci/{run_id}/summary.json")
    return 0 if summary.promoted or (not failed and (args.only or args.quick)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
