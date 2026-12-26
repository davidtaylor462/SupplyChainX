FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
ENV UV_HTTP_TIMEOUT=300
RUN pip install --no-cache-dir uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev && useradd --system app && mkdir -p var && chown app var
USER app
ENV PATH=/app/.venv/bin:$PATH
EXPOSE 8020
CMD ["uvicorn", "--factory", "supplychainx.api.main:create_app", "--host", "0.0.0.0", "--port", "8020"]
