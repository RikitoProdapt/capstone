"""収益保証と請求の問い合わせのつなぎ。課題文の発展要件「確定した料金の誤りが、合う苦情を自動で更新する」。

- links: 結び付きと状態の写し、CRM への送り箱(決まった処理)。
- triage: dispute-triage-agentが、候補の苦情がその障害の苦情かを本文で判定する(LLM)。
- `python -m racopilot.disputes`: 判定を回し続けるプロセス。
"""
from racopilot.disputes.links import (
                                      deliver,
                                      for_incident,
                                      for_subscriber,
                                      hold_for_review,
                                      link_confirmed,
                                      link_later_complaints,
                                      mark_credited,
                                      pending,
                                      record_judgement,
                                      withdraw,
)

__all__ = ["deliver", "for_incident", "for_subscriber", "hold_for_review", "link_confirmed", "link_later_complaints",
           "mark_credited",
           "pending", "record_judgement", "withdraw"]
