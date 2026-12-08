# Docker image optimisation: single-stage vs multi-stage

This document records the measured effect of building the `backend` and
`frontend` images as **one stage** (build toolchain and runtime in the same
image) versus **multiple stages** (build in one image, copy only the artefact
into a small runtime image).

All numbers were measured on the local machine with Docker 29.10.1 and Docker
Compose 5.8.1, using the pinned base images already referenced by the project.
Both variants were started with Compose and passed their health checks.

## Method

1. Replace `backend/Dockerfile` and `frontend/Dockerfile` with a single-stage
   variant.
2. Build through Compose and record the image size:
   ```sh
   docker compose build backend frontend
   docker image inspect pfe-manager-backend:latest pfe-manager-frontend:latest \
     --format '{{index .RepoTags 0}} {{.Size}}'
   docker compose up -d database backend frontend   # health check
   ```
3. Restore the multi-stage Dockerfiles, rebuild and measure again with the same
   commands.

## Before: single stage

Build dependencies (`typescript`, `vite`, `eslint`, the whole `node_modules`
tree) stay in the image that also runs the application.

`backend/Dockerfile`

```dockerfile
FROM node:24-bookworm-slim
WORKDIR /app
COPY backend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY backend/ ./
RUN npx tsc --module commonjs --moduleResolution node
ENV NODE_ENV=production
EXPOSE 3000
CMD ["node", "dist/server.js"]
```

`frontend/Dockerfile`

```dockerfile
FROM node:24-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends nginx wget \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm exec -- vite build && cp -r dist/* /usr/share/nginx/html/
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
```

## After: multi-stage

The build stage produces `dist/`; the runtime stage installs only production
dependencies (backend) or copies the static files into nginx (frontend).

`backend/Dockerfile`

```dockerfile
FROM node:24-bookworm-slim AS build
WORKDIR /app
COPY backend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY backend/ ./
RUN npx tsc --module commonjs --moduleResolution node

FROM node:24-bookworm-slim AS runtime
ENV NODE_ENV=production
WORKDIR /app
COPY backend/package*.json ./
RUN npm ci --omit=dev --no-audit --no-fund \
    && npm rebuild bcrypt --foreground-scripts \
    && npm cache clean --force
COPY --from=build /app/dist ./dist
EXPOSE 3000
CMD ["node", "dist/server.js"]
```

`frontend/Dockerfile`

```dockerfile
FROM node:24-bookworm-slim AS build
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm exec -- vite build

FROM nginx:1.29-alpine AS runtime
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
```

## Results

| Image    | Single stage | Multi-stage | Saved        | Reduction |
| -------- | ------------ | ----------- | ------------ | --------- |
| backend  | 634.9 MB     | 390.9 MB    | 244.0 MB     | 38.4 %    |
| frontend | 875.9 MB     | 95.0 MB     | 780.9 MB     | 89.2 %    |
| **total**| **1510.8 MB**| **485.9 MB**| **1024.9 MB**| **67.8 %**|

Exact byte sizes reported by `docker image inspect`:

| Image    | Single stage (bytes) | Multi-stage (bytes) |
| -------- | -------------------- | ------------------- |
| backend  | 634 898 675          | 390 906 264         |
| frontend | 875 923 695          | 95 040 564          |

Both the single-stage and the multi-stage stacks reported `healthy` for
`database`, `backend` and `frontend` under `docker compose up -d`.

## Why the difference

- **Backend** (38 % smaller): the single stage keeps `typescript`, `vitest`,
  `nodemon`, `ts-node` and the rest of `devDependencies`. The runtime stage
  installs with `npm ci --omit=dev`, so only production packages are shipped.
- **Frontend** (89 % smaller): the single stage carries Node, npm, nginx and the
  full `node_modules` (Vite, ESLint, TypeScript, React dev tooling). The
  multi-stage version ships only the compiled `dist/` on top of nginx Alpine.
  This is the dominant optimisation: a ~50 MB runtime image instead of a full
  Node toolchain.
- The build cache still covers the heavy steps: the build stage is unchanged,
  only the final runtime layer is replaced.

## Trade-offs

- Multi-stage Dockerfiles are slightly longer and a `COPY --from=<stage>` is
  needed.
- Build time is roughly the same (the same build work happens), while pull and
  deploy time are much lower because the final images are smaller.
- The runtime image no longer contains compilers or dev tooling, which is both
  smaller and a smaller attack surface.
