FROM golang:1.22.5-bookworm
ARG REVIVE=v1.3.9
RUN apt-get update && apt-get install -y --no-install-recommends python3 \
 && GOBIN=/usr/local/bin go install github.com/mgechev/revive@${REVIVE} \
 && apt-get clean && rm -rf /var/lib/apt/lists/* /root/go /go/pkg
USER 65534:65534
