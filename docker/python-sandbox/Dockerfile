FROM python:3.12-slim

RUN pip install --no-cache-dir \
    pytest \
    trustme \
    charset_normalizer \
    idna \
    certifi \
    "urllib3>=2,<3" \
    PySocks

RUN useradd --create-home --shell /bin/bash sandbox \
    && mkdir -p /work \
    && chown -R sandbox:sandbox /work

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

USER sandbox
WORKDIR /work
