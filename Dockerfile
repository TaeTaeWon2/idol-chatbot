FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv

ENV UV_NO_CACHE=1 PATH="/app/.venv/bin:$PATH"
WORKDIR /app

COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --locked --no-dev

COPY app/ ./app/
COPY data/ ./data/

RUN useradd --create-home chatbot \
    && install -d -o chatbot -g chatbot /var/lib/idol-chatbot \
    && mkdir /app/photos

ARG GIT_SHA=unknown
ENV GIT_SHA=$GIT_SHA

USER chatbot
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
