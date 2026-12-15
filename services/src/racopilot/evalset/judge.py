"""採点役の LLM。答えの文から値を取り出すことと、文の意味の判断(正しさ、分かりやすさ、根拠への忠実さ)だけをする。

採点役には、正解の値を「答えと比べさせる」のでなく、答えから値を「取り出させて」、比べるのは機械がする
(原因の順位、額)。請求の説明の正しさ・分かりやすさ・忠実さは文の意味の判断なので、採点役が決め、理由を残す。
採点役が答えを返せないときは、その問いを「採点できない」として数える(点を付けない)。
"""
from __future__ import annotations

import json
import re
from typing import Any

from racopilot.copilot.llm import LLMClient, LLMUnavailable

_SYSTEM = ("You grade answers written by a revenue-assurance copilot for a prepaid telecom operator in India. "
           "All amounts in the records are Indian rupees, whether or not a currency is written. Judge substance, "
           "not formatting: rounding, thousands separators, units written out and paraphrase are fine. "
           "Reply with one JSON object and nothing else.")
# 根拠をこれより長くは渡さない。超えるときは採点しない(途中で切った根拠で採点すると、正しい文まで「根拠が無い」になる)
MAX_EVIDENCE_CHARS = 200_000


class Judge:
    def __init__(self, llm: LLMClient):
        self._llm = llm
        self.calls = 0

    def _ask(self, prompt: str) -> dict[str, Any] | None:
        self.calls += 1
        try:
            reply = self._llm.create(system=[{"type": "text", "text": _SYSTEM}],
                                     messages=[{"role": "user", "content": [{"type": "text", "text": prompt}]}],
                                     tools=[])
        except LLMUnavailable:
            return None
        text = "".join(b.text for b in reply.content if b.type == "text")
        m = re.search(r"\{.*\}", text, re.DOTALL)
        try:
            out = json.loads(m.group(0)) if m else None
        except ValueError:
            return None
        return out if isinstance(out, dict) else None

    def causes(self, answer: str, choices: tuple[str, ...]) -> list[str] | None:
        """答えが挙げた原因を、答えの中の順位のまま、選択肢の語に直して返す。挙げていなければ []。"""
        out = self._ask(
            f"Categories: {', '.join(choices)}.\n"
            "List the root-cause categories this answer puts forward, most likely first, using only the categories "
            "above. Count a category only if the answer presents it as a cause of the incident (not if it rules it "
            'out). Reply {"causes": [...]}.\n\nANSWER:\n' + answer)
        if out is None or not isinstance(out.get("causes"), list):
            return None
        return [c for c in out["causes"] if c in choices]

    def impact(self, answer: str) -> float | None | bool:
        """答えが示した、このインシデントで危険にさらされた額(取りすぎと取り漏れの合計、ルピー)。示していなければ False。"""
        out = self._ask(
            "What total revenue amount at risk (over-charged plus under-charged, in rupees) does this answer state "
            "for the incident? Use the answer's own figure; do not compute one from other numbers. "
            'Reply {"amount": <number or null if the answer states none>}.\n\nANSWER:\n' + answer)
        if out is None:
            return None
        amount = out.get("amount")
        return False if amount is None else float(amount)

    def bill(self, answer: str, truth: str) -> dict[str, Any] | None:
        """請求の説明の正しさ(本当の原因を言い当てたか)と分かりやすさ(1〜5)。"""
        out = self._ask(
            "A subscriber asked why they were charged. The verified cause, from the operator's own investigation, "
            f"is: {truth}\n\n"
            "1. correct: does the answer identify this cause for the subscriber's charge (true/false)? An answer that "
            "says it cannot confirm, or blames something else, is not correct.\n"
            "2. clarity: how clear is the explanation for a contact-centre agent to relay to the subscriber "
            "(1 = confusing, 5 = clear, specific and actionable)?\n"
            'Reply {"correct": true|false, "clarity": 1-5, "reason": "<one sentence>"}.\n\nANSWER:\n' + answer)
        if out is None or not isinstance(out.get("correct"), bool):
            return None
        return {"correct": out["correct"], "clarity": out.get("clarity"), "reason": str(out.get("reason", ""))[:300]}

    def faithful(self, answer: str, evidence: str) -> dict[str, Any] | None:
        """答えの、事実を述べた文が、渡した根拠(システムの記録)で支えられているか。根拠が長すぎれば None。"""
        if len(evidence) > MAX_EVIDENCE_CHARS:
            return None
        out = self._ask(
            "EVIDENCE is the system record the answer was written from. Is every factual claim in ANSWER "
            "(numbers, causes, dates, counts) supported by EVIDENCE? Statements that something is unknown or "
            'missing count as supported. Reply {"faithful": true|false, "unsupported": ["<claim>", ...]}.\n\n'
            f"EVIDENCE:\n{evidence}\n\nANSWER:\n{answer}")
        if out is None or not isinstance(out.get("faithful"), bool):
            return None
        return {"faithful": out["faithful"], "unsupported": [str(c)[:200] for c in out.get("unsupported") or []][:5]}
