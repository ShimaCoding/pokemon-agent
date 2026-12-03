# syntax=docker/dockerfile:1
# The Rust engine's image. Build context: this directory (docker-compose.yml: ./agent-rs).

# ── builder ───────────────────────────────────────────────────────────────────
# Same toolchain as ../rust-toolchain.toml (backend/tests/test_deploy_config.py).
FROM rust:1.100.1-slim-bookworm AS builder

# The build runs on the production host next to the app: two jobs keep it from starving it.
ENV CARGO_BUILD_JOBS=2 \
    CARGO_TERM_COLOR=never

WORKDIR /app

COPY Cargo.toml Cargo.lock build.rs ./
COPY src ./src

# --locked: the exact versions of Cargo.lock, as `uv sync --frozen` does for the backend.
# The registry and target caches survive between builds, so a redeploy recompiles this crate only.
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/app/target \
    cargo build --release --locked && cp target/release/agent-rs /agent-rs

# ── runtime ───────────────────────────────────────────────────────────────────
FROM debian:bookworm-slim AS runtime

# TLS to Groq and the MCP server is verified against the system certificates.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && addgroup --system --gid 1001 appgroup \
    && adduser --system --uid 1001 --gid 1001 --no-create-home appuser \
    && mkdir -p /app/data \
    && chown appuser:appgroup /app/data

WORKDIR /app

COPY --from=builder /agent-rs /usr/local/bin/agent-rs

ENV AGENT_RS_HOST=0.0.0.0 \
    AGENT_RS_PORT=8787 \
    AGENT_RS_SESSIONS_DIR=/app/data/sessions-rs

USER appuser

EXPOSE 8787

# The binary checks itself: the image has no curl.
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD ["agent-rs", "--healthcheck"]

CMD ["agent-rs"]
