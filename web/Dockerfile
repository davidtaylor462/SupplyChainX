FROM node:24-slim AS build
RUN npm install -g pnpm@11.9.0
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile --fetch-timeout=600000 --fetch-retries=5
COPY . .
# The rewrite target is fixed at build time.
ENV STANDALONE=1 API_URL=http://api:8020 NEXT_TELEMETRY_DISABLED=1
RUN pnpm build

FROM node:24-slim
WORKDIR /app
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
USER node
ENV HOSTNAME=0.0.0.0 PORT=3020 NODE_ENV=production
EXPOSE 3020
CMD ["node", "server.js"]
