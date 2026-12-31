# One image for the api, worker, scheduler, extractor and the set-up steps.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
WORKDIR /app
RUN pip install --no-cache-dir uv==0.12.5
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN groupadd --gid 10001 es && useradd --uid 10001 --gid 10001 --home-dir /app --no-create-home --shell /usr/sbin/nologin es \
    && useradd --uid 10002 --gid 10001 --home-dir /tmp --no-create-home --shell /usr/sbin/nologin extractor \
    && install -d -o 10001 -g 10001 -m 750 /var/lib/enterprise-search /var/lib/enterprise-search/objects /var/lib/enterprise-search/uploads \
    && install -d -o 10001 -g 10001 -m 770 /run/extractor
COPY --from=build /opt/venv /opt/venv
COPY alembic.ini /app/
COPY alembic /app/alembic
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
WORKDIR /app
USER 10001:10001
ENTRYPOINT ["python", "-m", "enterprise_search.cli"]
CMD ["api"]
