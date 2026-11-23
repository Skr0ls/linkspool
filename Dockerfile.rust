FROM rust:1.92-bookworm AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src/ src/
RUN cargo build --locked --release

FROM debian:bookworm-slim
ARG APP_UID=1000
ARG APP_GID=1000
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libcurl4 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o "$APP_UID" -g "$APP_GID" \
        /var/lib/liberty/subscription /var/lib/liberty/tokens
COPY --from=build /src/target/release/liberty-converter /usr/local/bin/liberty-converter
USER ${APP_UID}:${APP_GID}
