FROM ruby:3.3.4-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 build-essential pkg-config libyaml-dev \
    && rm -rf /var/lib/apt/lists/* \
    && gem install --no-document rubocop -v 1.65.0
USER 65534:65534
