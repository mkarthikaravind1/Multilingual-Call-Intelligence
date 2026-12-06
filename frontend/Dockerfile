# Builds the web app and serves it with nginx, which also proxies /api (and
# its WebSockets) to the backend so the browser talks to one origin.
FROM node:22.23.5-alpine@sha256:4e5e4d771c83a7427bf92fa7706b43a3bb0e0374ff2583319a4af2e46e05e694 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Empty = same origin as the web app (the nginx proxy below).
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

FROM nginx:1.30.8-alpine@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3
# Alpine's security fixes released since the pinned image was built.
RUN apk upgrade --no-cache
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
# Where the API is reachable from this container.
ENV API_UPSTREAM=http://backend:8000
EXPOSE 80
