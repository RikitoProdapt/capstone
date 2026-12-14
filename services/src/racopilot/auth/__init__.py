"""認証と権限。試作では社内の IdP の代わりに、業務の置き場の利用者表と JWT で代用する。

- 利用者、役割、権限(unmask)は PostgreSQL に置く。パスワードは argon2 のハッシュ。
- セッションは JWT。ただし JWT を信じるのは「誰の、どのセッションか」まで。
  リクエストのたびに、セッションが生きているか、利用者が有効か、いまの役割は何かを PostgreSQL で確かめる。
- 何ができるかは `policy.py` の表で決め、`enforce` の1か所で判定する。
"""
from racopilot.auth.policy import Denied, Principal, enforce, enforce_subscriber  # noqa: F401
