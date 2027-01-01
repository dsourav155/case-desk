# The API for the live server. Build it with: docker build api

FROM python:3.13.18-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS base
WORKDIR /app

FROM base AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.15@sha256:e590846f4776907b254ac0f44b5b380347af5d90d668138ca7938d1b0c2f98d3 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# The dependencies first, so that a change in our own code doesn't install them again.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src src
RUN uv sync --frozen --no-dev --no-editable

FROM base
ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
COPY --from=build /app/.venv .venv
COPY pyproject.toml start.sh ./
COPY migrations migrations
# Not root, and every file belongs to root, so the app can't change itself.
USER 10001:10001
CMD ["./start.sh"]
