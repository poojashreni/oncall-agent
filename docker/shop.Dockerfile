# One image for all shop services; compose and Kubernetes choose the start command.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
RUN useradd -m -u 1000 shop && mkdir /app && chown shop /app
USER 1000
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_NO_CACHE=1

COPY --chown=shop pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-default-groups --no-install-project
COPY --chown=shop src ./src
RUN uv sync --frozen --no-default-groups

EXPOSE 8000
CMD ["uvicorn", "--factory", "shop.storefront:main", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
