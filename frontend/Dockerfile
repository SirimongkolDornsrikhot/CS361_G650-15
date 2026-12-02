# Build stage
FROM node:20-alpine AS builder

WORKDIR /app

COPY package*.json ./
RUN npm ci

COPY . .

ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
# Browser-side base URL (download links, Swagger link). The browser is outside
# the Docker network, so this must be a host-reachable address, NOT a service name.
ARG NEXT_PUBLIC_API_BROWSER_URL=http://localhost:8000/api/v1
ENV NEXT_PUBLIC_API_BROWSER_URL=$NEXT_PUBLIC_API_BROWSER_URL
# Optional: internal backend origin for the same-origin /api/v1 proxy
# (see next.config.js). Empty keeps the browser calling the API directly.
ARG API_PROXY_TARGET=
ENV API_PROXY_TARGET=$API_PROXY_TARGET
ARG NEXT_PUBLIC_DEMO_MODE=false
ENV NEXT_PUBLIC_DEMO_MODE=$NEXT_PUBLIC_DEMO_MODE

RUN npm run build

# Production stage
FROM node:20-alpine AS runner

WORKDIR /app
RUN chown node:node /app

ENV NODE_ENV=production

COPY --from=builder --chown=node:node /app/package*.json ./
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static
COPY --from=builder --chown=node:node /app/public ./public

USER node

EXPOSE 3000

ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD wget --quiet --spider http://127.0.0.1:3000/dashboard/public || exit 1

CMD ["node", "server.js"]
