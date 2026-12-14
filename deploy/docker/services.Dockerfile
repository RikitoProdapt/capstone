# Python の部品(API、取り込み、検知、保管庫、文書の取り込み、実行)。起動する部品は compose の command で決める。
# 【未検証】Docker の無い PC で書いた。
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
WORKDIR /app
COPY services/pyproject.toml services/uv.lock ./
RUN uv sync --frozen --no-dev --extra embed --no-install-project
COPY services/src ./src
COPY store /store
RUN uv sync --frozen --no-dev --extra embed
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 STORE_DIR=/store
RUN useradd --system --uid 10001 app && mkdir -p /data && chown app /data
USER app
