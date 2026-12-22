FROM node:24.21.0-slim AS build

ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /srv/frontend

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
# The browser calls the API, so its address is compiled into the pages.
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
RUN npm run build

FROM node:24.21.0-slim

ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
WORKDIR /srv/frontend

COPY --from=build /srv/frontend/.next/standalone ./
COPY --from=build /srv/frontend/.next/static ./.next/static

USER node
EXPOSE 3000
CMD ["node", "server.js"]
