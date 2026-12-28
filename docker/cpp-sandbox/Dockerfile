FROM debian:trixie-slim

ARG BOOST_VERSION=1.93.0
ARG BOOST_UNDERSCORE=1_93_0

RUN apt-get update && apt-get install -y --no-install-recommends \
        clang \
        lld \
        libc++-dev \
        libc++abi-dev \
        cmake \
        ninja-build \
        curl \
        ca-certificates \
        tar \
        bzip2 \
        python3 \
        build-essential \
        pkg-config \
        libssl-dev \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /tmp/boost-src /opt/boost \
    && curl -fsSL "https://archives.boost.io/release/${BOOST_VERSION}/source/boost_${BOOST_UNDERSCORE}.tar.bz2" \
       | tar -xj -C /tmp/boost-src --strip-components=1 \
    && cd /tmp/boost-src \
    && ./bootstrap.sh --with-toolset=clang --prefix=/opt/boost \
    && ./b2 -j"$(nproc)" toolset=clang variant=debug link=shared threading=multi \
        cxxflags="-std=c++20 -fPIC" \
        --with-cobalt --with-process --with-filesystem --with-container \
        --with-context --with-thread --with-atomic --with-date_time --with-system \
        install \
    && rm -rf /tmp/boost-src

# Install Clang ASan/UBSan runtime separately so adding it reuses the cached Boost layer.
RUN apt-get update && apt-get install -y --no-install-recommends libclang-rt-19-dev \
    && rm -rf /var/lib/apt/lists/*

# Keep clean header include root at /opt/boost/include so -I/work/include overrides
# any patched target header deterministically.
RUN useradd --create-home --shell /bin/bash sandbox \
    && mkdir -p /work \
    && chown -R sandbox:sandbox /work

ENV LD_LIBRARY_PATH=/opt/boost/lib
ENV BOOST_ROOT=/opt/boost

USER sandbox
WORKDIR /work
