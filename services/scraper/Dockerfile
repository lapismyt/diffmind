FROM rust:1-bookworm AS builder

WORKDIR /app

COPY services/scraper/Cargo.toml services/scraper/Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs \
    && cargo build --release \
    && rm -rf src

COPY services/scraper/src ./src
RUN touch src/main.rs && cargo build --release

FROM debian:bookworm-slim AS runtime

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        chromium \
        ca-certificates \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /tmp --shell /usr/sbin/nologin app

COPY --from=builder /app/target/release/diffmind-scraper /usr/local/bin/diffmind-scraper

ENV CHROME_PATH=/usr/bin/chromium \
    HOME=/tmp \
    SCRAPER_PORT=8001 \
    RUST_LOG=info

USER app

EXPOSE 8001

CMD ["diffmind-scraper"]
