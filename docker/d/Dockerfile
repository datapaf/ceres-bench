FROM ubuntu:24.04 AS build
RUN apt-get update && apt-get install -y --no-install-recommends ldc dub git gcc ca-certificates libc6-dev
RUN git clone --depth 1 --branch v0.15.2 --recurse-submodules https://github.com/dlang-community/D-Scanner /src \
 && cd /src && dub build --build=release --compiler=ldc2 && cp bin/dscanner /usr/local/bin/dscanner

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ldc gcc libc6-dev python3 && rm -rf /var/lib/apt/lists/*
COPY --from=build /usr/local/bin/dscanner /usr/local/bin/dscanner
USER 65534:65534
