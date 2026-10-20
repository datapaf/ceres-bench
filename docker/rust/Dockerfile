FROM rust:1.80.0-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 \
 && rm -rf /var/lib/apt/lists/* && rustup component add clippy
# Optional: official cognitive-complexity analyzer; the built-in calculator is the fallback if this fails to build.
RUN (apt-get update && apt-get install -y --no-install-recommends build-essential pkg-config \
 && CARGO_HOME=/tmp/cargo cargo install rust-code-analysis-cli --version 0.0.25 --root /usr/local \
 && rm -rf /tmp/cargo /var/lib/apt/lists/*) || true
USER 65534:65534
