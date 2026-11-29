FROM node:22-bookworm-slim AS build

WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/index.html frontend/vite.config.js frontend/tsconfig.json ./
COPY frontend/src ./src
COPY frontend/public ./public
ENV VITE_API_BASE=/
RUN npm run build

FROM nginx:1.28-alpine
COPY docker/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
