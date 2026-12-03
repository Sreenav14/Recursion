FROM node:22-bookworm-slim AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html postcss.config.js tailwind.config.ts tsconfig.json vite.config.ts ./
COPY src ./src
RUN npm run build -- --mode local-compose

FROM node:22-bookworm-slim
COPY --from=build /.local/web-local-build/app.js /.local/web-local-build/app.css /assets/
COPY serve-local.cjs /run/web.cjs
USER node
EXPOSE 5174
CMD ["node", "/run/web.cjs"]
