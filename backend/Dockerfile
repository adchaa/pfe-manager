FROM node:24-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS build
WORKDIR /app
COPY backend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY backend/ ./
RUN npx tsc --module commonjs --moduleResolution node

FROM node:24-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS runtime
ENV NODE_ENV=production
WORKDIR /app
COPY backend/package*.json ./
RUN npm ci --omit=dev --no-audit --no-fund \
    && npm rebuild bcrypt --foreground-scripts \
    && npm cache clean --force
COPY --from=build /app/dist ./dist
# Run as the unprivileged `node` user shipped with the image (uid 1000).
# /app/uploads is created here so the named volume inherits its ownership.
RUN mkdir -p /app/uploads && chown -R node:node /app
USER node
EXPOSE 3000
CMD ["node", "dist/server.js"]
