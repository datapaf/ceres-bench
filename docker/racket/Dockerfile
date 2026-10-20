FROM racket/racket:8.14-full
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/* \
 && raco pkg install --auto --scope installation review
USER 65534:65534
