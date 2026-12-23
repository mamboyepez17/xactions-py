FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN --mount=type=secret,id=ca_bundle,target=/run/secrets/ca_bundle \
    if [ -f /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi; \
    pip install --no-cache-dir ".[mcp,excel]" && useradd --create-home worker && mkdir /data && chown worker /data
ENV XACTIONS_HOME=/data XACTIONS_REQUIRE_APPROVAL=1 PYTHONDONTWRITEBYTECODE=1
USER worker
ENTRYPOINT ["xactions"]
CMD ["--help"]
