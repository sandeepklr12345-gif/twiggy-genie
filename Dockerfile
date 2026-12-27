FROM rust:1.91-bookworm AS rust
FROM python:3.11-bookworm AS build
COPY --from=rust /usr/local/cargo /usr/local/cargo
COPY --from=rust /usr/local/rustup /usr/local/rustup
ENV CARGO_HOME=/usr/local/cargo RUSTUP_HOME=/usr/local/rustup PATH=/usr/local/cargo/bin:$PATH
WORKDIR /build
COPY pyproject.toml requirements.txt ./
COPY rust/commerce-core/ rust/commerce-core/
RUN sed '/^-e \.$/d; /^pytest==/d' requirements.txt > runtime.txt && \
    python -m pip wheel --no-cache-dir --wheel-dir=/wheels -r runtime.txt .

FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index /wheels/*.whl && python -m pip check
COPY twiggy/ twiggy/
COPY scripts/__init__.py scripts/seed_v1.py scripts/
COPY ops/__init__.py ops/serve.py ops/
USER 10001:10001
RUN python -c "import _commerce_rs, ops.serve, twiggy.identity, twiggy.agent.genie"
EXPOSE 10000
CMD ["python", "-m", "ops.serve"]
