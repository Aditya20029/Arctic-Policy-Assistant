FROM node:22-alpine AS base

WORKDIR /app

# ── Dependencies ──
FROM base AS deps
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --prefer-offline

# ── Build ──
FROM base AS builder
COPY --from=deps /app/node_modules ./node_modules
COPY frontend/ .

# Backend URL for API rewrites — resolved at build time
ARG NEXT_PUBLIC_API_URL=http://app:8000
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}

# Disable Next.js telemetry during build
ENV NEXT_TELEMETRY_DISABLED=1

RUN npm run build

# ── Production ──
FROM base AS runner

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# Run as non-root
RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

# Copy standalone output + static assets
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

CMD ["node", "server.js"]
