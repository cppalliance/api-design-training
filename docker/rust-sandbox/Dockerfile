FROM rust:slim

RUN useradd --create-home --shell /bin/bash sandbox \
    && mkdir -p /work /cargo-cache /adt-target \
    && chown -R sandbox:sandbox /work /cargo-cache /adt-target

ENV CARGO_HOME=/cargo-cache
ENV CARGO_NET_OFFLINE=true

USER sandbox
WORKDIR /work
