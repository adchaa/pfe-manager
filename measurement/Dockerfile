FROM ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f AS gitleaks
FROM aquasec/trivy:0.77.0@sha256:2549d88efbca87517ad102cbd43e741624b5ecd04cb86fa17798774f5a80844c AS trivy
FROM grafana/k6:2.4.0@sha256:70949facc324f13a8903d24ee5b817ff32aca02bda3458389611e6aa4b38a097 AS k6
FROM mcr.microsoft.com/playwright:v1.65.0-noble@sha256:9beb546099e11f52d62e505537914870e01a67e0e6b00ae41da4775324e73dbe

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=gitleaks /usr/bin/gitleaks /usr/local/bin/gitleaks
COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/trivy
COPY --from=k6 /usr/bin/k6 /usr/local/bin/k6
RUN python3 -m venv /opt/semgrep \
    && /opt/semgrep/bin/pip install --no-cache-dir --disable-pip-version-check semgrep==1.187.0
ENV PATH="/opt/semgrep/bin:${PATH}"

WORKDIR /opt/quality-measurement
COPY measurement/ /opt/quality-measurement/measurement/
RUN npm ci --prefix /opt/quality-measurement/measurement --no-audit --no-fund

ENTRYPOINT ["python3", "-m", "measurement"]
