# 事業者側の代役(記録の送り出しと、課金システムの代わり)。本番には無いコンポーネント。
# - opsim-engine(Rust): 送り手と過去づくり(simulator/engine)
# - opsim(Python): 世界とインシデントの段取り、苦情、タリフの PDF、正解の表、障害の指示(opsim.inject)、OCS の代役
FROM rust:1.89-bookworm AS engine
RUN apt-get update && apt-get install -y --no-install-recommends cmake && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY simulator/engine/Cargo.toml simulator/engine/Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs && cargo build --release && rm -rf src
COPY simulator/engine/src ./src
RUN touch src/main.rs && cargo build --release

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
WORKDIR /app
COPY simulator/pyproject.toml simulator/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY simulator/src ./src
RUN uv sync --frozen --no-dev
# 世界を作る公開データ(加入者の型、苦情の文、ミラノの集計)
COPY data/raw/telco-churn /app/data/raw/telco-churn
COPY data/raw/bitext /app/data/raw/bitext
COPY data/derived /app/data/derived
COPY --from=engine /src/target/release/opsim-engine /usr/local/bin/opsim-engine
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 OPSIM_ENGINE=/usr/local/bin/opsim-engine
