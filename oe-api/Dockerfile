FROM rust:1-slim-bookworm AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential cmake pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /usr/src/oe-api
ENV CARGO_BUILD_JOBS=2

COPY Cargo.toml Cargo.lock ./
COPY src ./src

RUN cargo build --release --locked --bin oe-api

FROM debian:bookworm-slim AS runtime

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/data/tmp /app/data/seed

WORKDIR /app

COPY --from=builder /usr/src/oe-api/target/release/oe-api /usr/local/bin/oe-api

ENV OE_HOST=0.0.0.0 \
    OE_PORT=8080 \
    OE_DB_PATH=/app/data/oe.sqlite3 \
    OE_SEED_DIR=/app/data/seed \
    SQLITE_TMPDIR=/app/data/tmp \
    RUST_LOG=oe_api=info,tower_http=info

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD ["/usr/local/bin/oe-api", "healthcheck"]

CMD ["/usr/local/bin/oe-api", "serve"]
