FROM node:24-bookworm-slim AS dependencies
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
RUN corepack enable
COPY pnpm-lock.yaml pnpm-workspace.yaml package.json ./
COPY client/ui/package.json client/ui/
COPY client/web/package.json client/web/
RUN pnpm install --frozen-lockfile --filter @alken/web...

FROM dependencies AS build
ENV ALKEN_STANDALONE=1
COPY client/web/tsconfig.json client/web/next.config.mjs client/web/
COPY client/web/app/customer/ client/web/app/customer/
RUN pnpm --filter @alken/web build

FROM node:24-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build /app/client/web/.next/standalone/ ./
COPY --from=build /app/client/web/.next/static/ ./client/web/.next/static/
USER node
CMD ["node", "client/web/server.js"]
