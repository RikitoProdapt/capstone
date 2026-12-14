# 事業者側の代役(記録の送り出しと、課金システムの代わり)。本番には無いコンポーネント。
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
WORKDIR /app
COPY simulator/pyproject.toml simulator/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY simulator/src ./src
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
