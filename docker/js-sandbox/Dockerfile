FROM node:22-slim

RUN mkdir -p /deps /work \
    && cd /deps \
    && npm init -y >/dev/null 2>&1 \
    && npm install --no-audit --no-fund --omit=optional \
        follow-redirects form-data https-proxy-agent \
        accepts body-parser content-disposition content-type cookie cookie-signature \
        debug depd encodeurl escape-html etag finalhandler fresh http-errors \
        merge-descriptors mime-types on-finished once parseurl proxy-addr qs \
        range-parser router send serve-static statuses type-is vary \
    && useradd --create-home --shell /bin/bash sandbox \
    && chown -R sandbox:sandbox /work /deps

ENV NODE_PATH=/deps/node_modules
USER sandbox
WORKDIR /work
