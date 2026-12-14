# Python の部品(API、取り込み、検知、保管庫、文書の取り込み、実行)。起動する部品は compose の command で決める。
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
WORKDIR /app
COPY services/pyproject.toml services/uv.lock ./
RUN uv sync --frozen --no-dev --extra embed --no-install-project
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 STORE_DIR=/store
# 埋め込みのモデルはビルドの時に入れておく。動いている間は外から取りに行かない。
ENV FASTEMBED_CACHE_PATH=/models HF_HOME=/tmp/hf
RUN python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='BAAI/bge-small-en-v1.5')" \
 && chmod -R a+rX /models && rm -rf /tmp/hf
ENV HF_HUB_OFFLINE=1
COPY services/src ./src
COPY store /store
RUN uv sync --frozen --no-dev --extra embed
RUN useradd --system --uid 10001 app && mkdir -p /data && chown app /data
USER app
