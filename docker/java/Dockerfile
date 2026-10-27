FROM eclipse-temurin:21.0.3_9-jdk
ARG CHECKSTYLE=10.17.0
RUN apt-get update && apt-get install -y --no-install-recommends python3 curl ca-certificates \
 && mkdir -p /opt/checkstyle \
 && curl -fsSL -o /opt/checkstyle/checkstyle.jar https://github.com/checkstyle/checkstyle/releases/download/checkstyle-${CHECKSTYLE}/checkstyle-${CHECKSTYLE}-all.jar \
 && mkdir -p /opt/javatuples \
 && curl -fsSL -o /opt/javatuples/javatuples-1.2.jar https://repo1.maven.org/maven2/org/javatuples/javatuples/1.2/javatuples-1.2.jar \
 && curl -fsSL -o /opt/checkstyle/google_checks.xml https://raw.githubusercontent.com/checkstyle/checkstyle/checkstyle-${CHECKSTYLE}/src/main/resources/google_checks.xml \
 && sed -i -e '/name="Indentation"/,/<\/module>/{s/"basicOffset" value="2"/"basicOffset" value="4"/;s/"braceAdjustment" value="2"/"braceAdjustment" value="0"/;s/"caseIndent" value="2"/"caseIndent" value="4"/;s/"throwsIndent" value="4"/"throwsIndent" value="8"/;s/"lineWrappingIndentation" value="4"/"lineWrappingIndentation" value="8"/;s/"arrayInitIndent" value="2"/"arrayInitIndent" value="4"/}' /opt/checkstyle/google_checks.xml \
 && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
USER 65534:65534
