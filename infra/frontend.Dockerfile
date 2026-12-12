# Образ frontend IT-HONA FINANCE (Next.js, next start). Собирается и запускается в GitHub CI (задание containers).
FROM node:22-bookworm-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts

FROM node:22-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build && npm prune --omit=dev

FROM node:22-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000
COPY --from=build --chown=node:node /app/package.json ./
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/.next ./.next
COPY --from=build --chown=node:node /app/messages ./messages
COPY --from=build --chown=node:node /app/next.config.ts ./
USER 1000
EXPOSE 3000
# Без npx: файловая система контейнера только для чтения, кеш npm писать некуда.
CMD ["node", "node_modules/next/dist/bin/next", "start", "-p", "3000"]
