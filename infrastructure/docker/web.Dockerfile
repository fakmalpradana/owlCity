FROM node:22.14.0-alpine3.21@sha256:9bef0ef1e268f60627da9ba7d7605e8831d5b56ad07487d24d1aa386336d1944

RUN addgroup -g 10001 -S owlcity \
    && adduser -u 10001 -S -G owlcity owlcity \
    && corepack enable \
    && corepack prepare pnpm@10.13.1 --activate

WORKDIR /workspace
COPY --chown=10001:10001 pnpm-workspace.yaml pnpm-lock.yaml ./
COPY --chown=10001:10001 apps/web/package.json apps/web/package.json
RUN pnpm install --frozen-lockfile
COPY --chown=10001:10001 apps/web apps/web
COPY --chown=10001:10001 packages packages

WORKDIR /workspace/apps/web
USER 10001:10001
