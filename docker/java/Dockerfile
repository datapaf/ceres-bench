FROM eclipse-temurin:21.0.3_9-jdk
ARG CHECKSTYLE=10.17.0
RUN apt-get update && apt-get install -y --no-install-recommends python3 curl ca-certificates \
 && mkdir -p /opt/checkstyle \
 && curl -fsSL -o /opt/checkstyle/checkstyle.jar https://github.com/checkstyle/checkstyle/releases/download/checkstyle-${CHECKSTYLE}/checkstyle-${CHECKSTYLE}-all.jar \
 && curl -fsSL -o /opt/checkstyle/google_checks.xml https://raw.githubusercontent.com/checkstyle/checkstyle/checkstyle-${CHECKSTYLE}/src/main/resources/google_checks.xml \
 && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
USER 65534:65534
