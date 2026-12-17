"""リリースの関門。3つの関門(functional、security、ai_quality)を回し、通ったか落ちたかを決める。

    python3 ci/gates.py --only functional   # 機能のテスト(試験用の DB と画面の依存は、無ければここで用意する)
    python3 ci/gates.py --only security     # 静的解析、依存と秘密の検査、漏れの試験、権限の否定テスト
    python3 ci/gates.py --only ai_quality   # 動いている環境(既定 127.0.0.1:8080 と data/)に対する AI 品質の評価
    python3 ci/gates.py                     # 全部
    python3 ci/gates.py --quick             # 遅い結合テストを省く(形を確かめる用。関門としては「回していない」)

- staging に上げるかを決めるのは、release/<日時> → main の PR で回す GitHub Actions(.github/workflows/release-gates.yml)だけ。
  全部の関門が通った PR を main に取り込むと、staging(VM)に載る。手元で回すのは、個別に確かめるため。
- 関門は functional → security → ai_quality の順に回す。1つ落ちても残りを回して、何が落ちるかを全部見せる。
- 実行の記録は `.work/ci/<実行ID>/` に書く(検査ごとのログと、まとめの summary.json。git には入れない。Actions では成果物に残す)。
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


@dataclass
class Check:
    name: str
    cwd: str
    cmd: list[str]
    slow: bool = False          # --quick で省く
    minimum: str = ""           # 課題文のどの最低条件にあたるか
    required: bool = False      # 落ちたら、同じ関門の残りの検査を回さない(後の検査が無駄になるとき)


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
    passed: bool = False
    reason: str = ""


def uv(*args: str) -> list[str]:
    return ["uv", "run", *args]


GATES: dict[str, list[Check]] = {
    # 課題文: 料金の突き合わせ、アラームのまとめ、影響の計算、調整の流れの、単体と結合のテスト
    "functional": [
        Check("pipeline (rating reconciliation, controls, intake)", "pipeline", ["mvn", "-q", "-B", "test"],
              slow=True, minimum="rating reconciliation"),
        # services の試験は全部回す(関門ごとに選ぶと、選び漏れた試験が関門に入らない。security と重なってよい)
        Check("services (detector, loader, analytics, degree, search, docintake, adjustment, copilot, API, evalset)",
              "services", uv("pytest", "-q", "-rs", "tests"),
              minimum="alarm correlation, impact calculation, adjustment workflow"),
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
        Check("leakage: masking and three sinks (prompts, index, logs)", "services",
              uv("pytest", "-q", "-rs", "tests", "-k", "leak or masking"),
              minimum="subscriber data leakage tests"),
        Check("leakage: intake output", "pipeline",
              ["mvn", "-q", "-B", "test", "-pl", "intake,masking", "-am"], slow=True,
              minimum="subscriber data leakage tests"),
        Check("access control negative tests", "services", uv("pytest", "-q", "tests/api_auth_test.py",
                                                              "tests/api_vault_test.py"),
              minimum="access control negative tests"),
        # 苦情の中のプロンプト注入、copilot 経由の通話履歴・位置、不正調査のメモ(課題文の否定テストの 4・1・3 の copilot の口)
        Check("access control negative tests (copilot)", "services",
              uv("pytest", "-q", "tests/api_copilot_test.py", "-k", "negative"),
              minimum="access control negative tests"),
    ],
    # 課題文: 原因の正解率、影響の見積もりの誤差、請求の説明の正しさの、ラベル付きの集合に対するしきい値
    "ai_quality": [
        # 動いている環境の検知が正解の表と合わなければ、LLM の評価に費用をかけない
        Check("detection matches the labelled set (no LLM)", ".", [sys.executable, "ci/truth_check.py"],
              minimum="5 labelled incidents", required=True),
        Check("labelled set: root cause, impact error, bill explanation", "services",
              uv("python", "-m", "racopilot.evalset", "--gate"), minimum="AI quality thresholds"),
        # 評価で LLM と話した後の環境を見回る(LLM への入力と応答・索引・ログに、仕込んだ平文が出ていないか)
        Check("leakage sweep after evaluation (prompts, index, logs)", ".", ["bash", "ci/leak_sweep.sh"],
              minimum="subscriber data leakage tests"),
    ],
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()


def prepare(log_dir: Path, gates: list[str]) -> None:
    """関門を回す前の用意。どの環境でも、このファイル1つを流せば回るようにする。
    - functional・security: 試験用の PostgreSQL・ClickHouse(dev/up.sh。TEST_POSTGRES_URL が無いとき)と、画面の依存(npm ci。
      node_modules が無いとき)
    - functional: pipeline の e2e の試験が使うデータセット(.work/ci-data。手元の data/ には触れない)。加入者はもとの大きさ、
      件数は課題文の目安(合計 約10万件)
    - 依存の検査に渡す一覧を、ロックファイルから作る(入れ直さない)"""
    if "functional" in gates:
        gen = ROOT / ".work" / "ci-data" / "generated"
        args = ["--seed", "7", "--scale", "1", "--peak-rate", "0.1"]
        # 生成器のコード(git の上の simulator/ の版。作業中の変更も含む)か引数が変われば作り直す。古いデータで試験しない
        stamp = " ".join([git("rev-parse", "HEAD:simulator"), git("diff", "HEAD", "--stat", "--", "simulator"), *args])
        stamp_file = gen.parent / "stamp.txt"
        if not (gen / "usage").is_dir() or not stamp_file.exists() or stamp_file.read_text(encoding="utf-8") != stamp:
            shutil.rmtree(gen.parent, ignore_errors=True)
            out = subprocess.run(uv("python", "-m", "opsim.generate", *args, "--out", str(gen), "--quiet"),
                                 cwd=ROOT / "simulator", capture_output=True, text=True, check=False)
            (log_dir / "prepare-data.log").write_text(out.stdout + out.stderr, encoding="utf-8")
            if out.returncode == 0:
                stamp_file.write_text(stamp, encoding="utf-8")
        os.environ["RA_GENERATED_DIR"] = str(gen)
    if {"functional", "security"} & set(gates):
        if not os.environ.get("TEST_POSTGRES_URL"):
            out = subprocess.run(["bash", "dev/up.sh"], cwd=ROOT, capture_output=True, text=True, check=False)
            (log_dir / "prepare-db.log").write_text(out.stderr, encoding="utf-8")
            for line in out.stdout.splitlines():
                if line.startswith("export ") and "=" in line:
                    k, v = line[len("export "):].split("=", 1)
                    os.environ[k] = v
        if not (ROOT / "console" / "node_modules").is_dir():
            out = subprocess.run([shutil.which("npm") or "npm", "ci", "--no-audit", "--no-fund"], cwd=ROOT / "console",
                                 capture_output=True, text=True, check=False)
            (log_dir / "prepare-console.log").write_text(out.stdout + out.stderr, encoding="utf-8")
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
    env = {**os.environ, "CI": "1"}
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
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", choices=list(GATES), help="1つの関門だけ回す(上げない)")
    ap.add_argument("--quick", action="store_true", help="遅い検査を省く(上げない)")
    ap.add_argument("--label", default="", help="実行の記録に付ける名前(例: blocked-security)")
    args = ap.parse_args()

    commit = git("rev-parse", "HEAD") or "unknown"
    dirty = bool(git("status", "--porcelain"))
    now = datetime.now(timezone.utc)
    run_id = now.strftime("%Y%m%dT%H%M%SZ") + "-" + commit[:8] + (f"-{args.label}" if args.label else "")
    log_dir = ROOT / ".work" / "ci" / run_id
    log_dir.mkdir(parents=True, exist_ok=True)
    summary = Summary(run_id, commit, dirty, now.isoformat(timespec="seconds"))
    prepare(log_dir, [args.only] if args.only else list(GATES))

    for gate, checks in GATES.items():
        if args.only and gate != args.only:
            continue
        print(f"== {gate}")
        blocked = ""
        for check in checks:
            if blocked:
                result = Result(gate, check.name, "skipped", 0.0, "", check.minimum)
            else:
                result = run_check(gate, check, log_dir, args.quick)
                if result.status == "failed" and check.required:
                    blocked = check.name
            summary.results.append(result)
            print(f"   {result.status:8} {result.seconds:7.1f}s  {check.name}" + (f"(前の「{blocked}」が落ちたので回さない)" if result.status == "skipped" and blocked else ""))
        statuses = [r.status for r in summary.results if r.gate == gate]
        summary.gates[gate] = ("failed" if "failed" in statuses else
                               "incomplete" if "skipped" in statuses else "passed")

    failed = [g for g, s in summary.gates.items() if s == "failed"]
    summary.passed = not failed and all(s == "passed" for s in summary.gates.values())
    summary.reason = ("関門が落ちた: " + ", ".join(failed) if failed else
                      "通った" if summary.passed else "全部は回していない(--quick)")
    (log_dir / "summary.json").write_text(json.dumps(asdict(summary), indent=2, ensure_ascii=False), encoding="utf-8")
    print()
    print(("PASSED: " if summary.passed else "NOT PASSED: ") + summary.reason)
    print(f"記録: .work/ci/{run_id}/summary.json")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
