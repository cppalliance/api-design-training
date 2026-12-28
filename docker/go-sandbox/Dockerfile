FROM golang:1.24-alpine

RUN adduser -D -s /bin/sh sandbox \
    && mkdir -p /work \
    && chown -R sandbox:sandbox /work

ENV CGO_ENABLED=0
ENV GO111MODULE=on
ENV GOPROXY=off

USER sandbox
WORKDIR /work
