FROM ubuntu:24.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends rsync \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --user-group --no-create-home eve-sentry
