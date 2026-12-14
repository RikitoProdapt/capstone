# 画面。ビルドした静的ファイルを nginx で配り、/api は API に中継する。
# 【未検証】Docker の無い PC で書いた。
FROM node:24-slim AS build
WORKDIR /src
COPY console/package.json console/package-lock.json ./
RUN npm ci
COPY console/ ./
ENV VITE_API_BASE=/api/v1 VITE_FIXTURES=0
RUN npm run build

FROM nginx:1.31.2
COPY deploy/docker/console.nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
