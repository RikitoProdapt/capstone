"""保管庫。トークン ↔ 平文の対応を、業務の置き場とは別のデータベースに暗号化して持つ。解除はここだけ。"""
from .store import Vault, load_vault_key

__all__ = ["Vault", "load_vault_key"]
