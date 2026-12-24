# The pages
FROM node:22-alpine AS pages
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# The server, as one file that needs nothing else
FROM rust:1.100-alpine AS server
RUN apk add --no-cache build-base cmake perl
WORKDIR /build
# The libraries first, against an empty program: they're built again only when they change.
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs && cargo build --release --locked && rm -r src
COPY src src
COPY device device
RUN touch src/main.rs && cargo build --release --locked && mkdir /data

FROM gcr.io/distroless/static-debian12
COPY --from=server /build/target/release/dashboard /usr/local/bin/dashboard
COPY --from=server --chown=10001:10001 /data /data
COPY --from=pages /build/dist /pages
ENV DATABASE=/data/dashboard.db \
    PHONE_APPS_DIR=/data/phone-apps \
    DEPLOY_STATE_DIR=/deploy \
    BACKUP_STATUS_FILE=/backups/status.json \
    PAGES_DIR=/pages
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --start-interval=1s --retries=3 CMD ["dashboard", "healthcheck"]
ENTRYPOINT ["dashboard"]
CMD ["serve"]
