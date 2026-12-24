# MICH Sim web (Next.js standalone). Build context: web/
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:22-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

# Test image: `docker build --target test --build-context examples=api-examples -t mich-sim-web-test web && docker run --rm mich-sim-web-test`
# (run from the repo root: the shared API examples live outside this build context, so they come in as a named context and land in /api-examples,
# where the tests import them from. Types and tests: `npm run typecheck` covers tests/, which the production build's tsconfig leaves out.)
# The named context below replaces this empty stage; without it (a plain build, or the legacy builder) the stage is just empty.
FROM scratch AS examples

FROM deps AS test
WORKDIR /app
COPY . .
COPY --from=examples . /api-examples
CMD ["sh", "-c", "npm run typecheck && npm test"]

FROM node:22-alpine AS runtime
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0 API_URL=http://mich-sim-api:8000
WORKDIR /app
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/public ./public
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3000/healthz >/dev/null || exit 1
CMD ["node", "server.js"]
