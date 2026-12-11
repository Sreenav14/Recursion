FROM python:3.13.18-slim AS base

WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1

FROM base AS fixture-export
COPY benchmarks/synthetic/recursion_benchmarks/smoke_fixture.json /tmp/smoke_fixture.json
RUN python -c 'import json; f = json.load(open("/tmp/smoke_fixture.json")); json.dump({k: f[k] for k in ("documents", "questions")}, open("/tmp/public_inputs.json", "w"))'

FROM base AS core-runtime
COPY workers/execution/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt

FROM core-runtime AS execution
COPY src/research/__init__.py /app/src/research/__init__.py
COPY src/research/kernel /app/src/research/kernel
COPY src/research/experiments /app/src/research/experiments
COPY workers/execution/main.py /app/workers/execution/main.py
COPY --from=fixture-export /tmp/public_inputs.json /app/workers/execution/public_inputs.json
USER 10001:10001

ENTRYPOINT ["python", "/app/workers/execution/main.py"]

FROM core-runtime AS cli-runtime
COPY src/research /app/src/research
COPY benchmarks/synthetic/recursion_benchmarks/smoke_fixture.json /app/src/recursion_benchmarks/smoke_fixture.json
COPY benchmarks/synthetic/recursion_benchmarks/repository_inventory.py /app/src/recursion_benchmarks/repository_inventory.py
COPY benchmarks/synthetic/recursion_benchmarks/repository_flags.py /app/src/recursion_benchmarks/repository_flags.py
COPY benchmarks/synthetic/recursion_benchmarks/repository_flags_cases.py /app/src/recursion_benchmarks/repository_flags_cases.py
USER 10001:10001

ENTRYPOINT ["python", "-m", "research.cli"]

FROM cli-runtime AS cli
COPY benchmarks/synthetic/recursion_benchmarks/repository_confirmation_cases.py /app/src/recursion_benchmarks/repository_confirmation_cases.py

FROM cli AS evaluator
COPY workers/evaluation/main.py /app/workers/evaluation/main.py

ENTRYPOINT ["python", "/app/workers/evaluation/main.py"]

FROM cli-runtime AS research
USER root
COPY workers/research/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt
COPY workers/research/main.py /app/workers/research/main.py
USER 10001:10001

ENTRYPOINT ["python", "/app/workers/research/main.py"]

FROM cli-runtime AS knowledge
COPY workers/knowledge/main.py /app/workers/knowledge/main.py

ENTRYPOINT ["python", "/app/workers/knowledge/main.py"]

FROM cli-runtime AS campaigns
USER root
ARG INSTALL_DURABLE_RANKING=0
COPY workers/campaigns/requirements.txt /tmp/requirements.txt
COPY infrastructure/storage/requirements.txt /tmp/storage-requirements.txt
COPY migrations/requirements.txt /tmp/data-requirements.txt
RUN set -- -r /tmp/requirements.txt; \
    if [ "$INSTALL_DURABLE_RANKING" = 1 ]; then set -- "$@" -r /tmp/storage-requirements.txt -r /tmp/data-requirements.txt; fi; \
    python -m pip install --no-cache-dir --only-binary=:all: "$@"
COPY workers/campaigns/main.py /app/workers/campaigns/main.py
USER 10001:10001

ENTRYPOINT ["python", "/app/workers/campaigns/main.py"]

FROM cli-runtime AS api
USER root
ARG INSTALL_API_MODEL_RUNTIME=0
ARG INSTALL_API_DATABASE=0
COPY workers/api/requirements.txt /tmp/requirements.txt
COPY infrastructure/storage/requirements.txt /tmp/storage-requirements.txt
COPY workers/research/requirements.txt /tmp/model-requirements.txt
COPY migrations/requirements.txt /tmp/data-requirements.txt
RUN set -- -r /tmp/requirements.txt -r /tmp/storage-requirements.txt; \
    if [ "$INSTALL_API_MODEL_RUNTIME" = 1 ]; then set -- "$@" -r /tmp/model-requirements.txt; fi; \
    if [ "$INSTALL_API_DATABASE" = 1 ]; then set -- "$@" -r /tmp/data-requirements.txt; fi; \
    python -m pip install --no-cache-dir --only-binary=:all: "$@"
COPY workers/api/main.py /app/workers/api/main.py
USER 10001:10001

ENTRYPOINT ["python", "/app/workers/api/main.py"]

FROM base AS migrate
COPY migrations/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt
COPY alembic.ini /app/alembic.ini
COPY migrations/ /app/migrations/
USER 10001:10001

ENTRYPOINT ["alembic"]

FROM golang:1.26.11-alpine3.23@sha256:23f198931d4bd83b4f5a613bd75656257ae8bf832dcbc2db80e1050b5219ca2a AS minio-client
RUN CGO_ENABLED=0 GOTOOLCHAIN=local GOBIN=/out go install -trimpath \
    github.com/minio/mc@RELEASE.2025-08-13T08-35-41Z

FROM base AS storage-init
COPY infrastructure/storage/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt
COPY infrastructure/storage/init_buckets.py /app/init_buckets.py
COPY --from=minio-client /out/mc /usr/local/bin/mc
USER 10001:10001

ENTRYPOINT ["python", "/app/init_buckets.py"]

FROM storage-init AS private-import
USER root
COPY migrations/requirements.txt /tmp/data-requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/data-requirements.txt
COPY src/research /app/src/research
COPY workers/evaluation/import_private.py /app/workers/evaluation/import_private.py
USER 10001:10001

ENTRYPOINT ["python", "/app/workers/evaluation/import_private.py", "--local-compose"]

FROM private-import AS private-evaluator
COPY workers/evaluation/score_private.py /app/workers/evaluation/score_private.py
COPY benchmarks/synthetic/recursion_benchmarks/repository_inventory.py /app/src/recursion_benchmarks/repository_inventory.py
COPY benchmarks/synthetic/recursion_benchmarks/repository_flags.py /app/src/recursion_benchmarks/repository_flags.py
COPY benchmarks/synthetic/recursion_benchmarks/repository_flags_cases.py /app/src/recursion_benchmarks/repository_flags_cases.py
COPY benchmarks/synthetic/recursion_benchmarks/repository_confirmation_cases.py /app/src/recursion_benchmarks/repository_confirmation_cases.py
ENTRYPOINT ["python", "/app/workers/evaluation/score_private.py", "--local-compose"]

FROM private-import AS report-publisher
COPY workers/campaigns/publish_report.py /app/workers/campaigns/publish_report.py
ENTRYPOINT ["python", "/app/workers/campaigns/publish_report.py"]
