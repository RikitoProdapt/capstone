"""`python -m racopilot.evalset`。終わりの値: 0 = 通過(--gate のとき)/ 評価できた、1 = しきい値に届かない、
2 = 評価できない(API に届かない、正解の表が無い、採点役の鍵が無い)。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def main() -> int:
    ap = argparse.ArgumentParser(description="AI 品質の評価(正解の表に対して、動いている API を採点する)")
    ap.add_argument("--base", default="http://127.0.0.1:8080/api/v1")
    ap.add_argument("--data", type=Path, default=ROOT / "data", help="generated/ と landing/ のある場所")
    ap.add_argument("--users", type=Path, default=ROOT / ".secrets" / "demo-users.json")
    ap.add_argument("--mask-key", type=Path, default=ROOT / ".secrets" / "mask.key",
                    help="正解の平文の番号・装置を、システムと同じトークンにするための鍵")
    ap.add_argument("--judge-model", default="gpt-6.1-sol")
    ap.add_argument("--out", type=Path, default=None, help="結果を書く場所(既定 .work/eval/<時刻>。git には入れない)")
    ap.add_argument("--subscribers-per-incident", type=int, default=3)
    ap.add_argument("--gate", action="store_true", help="しきい値に届かなければ 1 で終わる")
    ap.add_argument("--detector-only", action="store_true",
                    help="検知の層だけを測る(インシデントの対応、原因の順位、影響額)。LLM を呼ばず、鍵も要らない")
    a = ap.parse_args()

    from racopilot.config import Settings
    from racopilot.copilot.llm import OpenAILLM
    from racopilot.masking import Masker

    from . import run, truth
    from .client import Api, ApiError, http_transport
    from .judge import Judge

    if not (a.data / "generated" / "ground_truth.json").exists():
        print(f"評価できない: 正解の表が無い({a.data}/generated/ground_truth.json)", file=sys.stderr)
        return 2
    key = Settings.from_env().openai_api_key
    if not key and not a.detector_only:
        print("評価できない: 採点役の LLM の鍵が無い(OPENAI_API_KEY か Key Vault)", file=sys.stderr)
        return 2
    masker = Masker.from_files(a.mask_key.read_bytes().strip(), a.data / "landing" / "ref")
    passwords = {u["user_id"]: u["password"] for u in json.loads(a.users.read_text(encoding="utf-8"))["users"]}
    api = Api(http_transport(a.base), passwords)
    judge = None if a.detector_only else Judge(OpenAILLM(key, model=a.judge_model))
    try:
        rep = run.evaluate(api, judge, truth.load(a.data, masker), masker, a.data,
                           run.Options(subscribers_per_incident=a.subscribers_per_incident,
                                       detector_only=a.detector_only))
    except (ApiError, OSError) as exc:
        print(f"評価できない: API に聞けない({exc})", file=sys.stderr)
        return 2

    out = a.out or ROOT / ".work" / "eval" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True)
    (out / "rows.json").write_text(json.dumps(rep.rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps({"metrics": rep.metrics, "gate": rep.gate, "passed": rep.passed,
                                                  "judge_model": None if judge is None else a.judge_model,
                                                  "judge_calls": 0 if judge is None else judge.calls},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "report.md").write_text(run.markdown(rep), encoding="utf-8")
    print(run.markdown(rep))
    print(f"結果: {out}")
    return 1 if a.gate and not rep.passed else 0


if __name__ == "__main__":
    sys.exit(main())
