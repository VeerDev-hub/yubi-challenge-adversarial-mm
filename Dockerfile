# Reproducible image: base pinned by digest, dependencies pinned by version AND hash.
FROM python:3.12.7-slim-bookworm@sha256:60d9996b6a8a3689d36db740b49f4327be3be09a21122bd02fb8895abb38b50d

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    HYPOTHESIS_PROFILE=ci

WORKDIR /app

# Dependency layer first, so it is cached independently of source changes
COPY requirements.lock .
RUN pip install --require-hashes --no-deps -r requirements.lock

COPY pyproject.toml README.md ./
COPY src ./src
COPY tests ./tests
COPY scripts ./scripts

# Runs as root on purpose: ./reports is bind-mounted from the host, and a fixed non-root
# UID could not write to it on Linux hosts, which would fail automated evaluation.
RUN mkdir -p /app/reports

# Default: invariant test suite, then the out-of-sample evaluation + benchmarks + reports.
# Fails (non-zero exit) on any test failure or any invariant violation.
CMD ["sh", "scripts/run_all.sh"]
