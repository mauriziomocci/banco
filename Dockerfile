FROM node:22-slim AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM python:3.13-slim
RUN apt-get update \
  && apt-get install -y --no-install-recommends git openssh-client ca-certificates curl make procps tini \
  && rm -rf /var/lib/apt/lists/*
COPY --from=web /usr/local/bin/node /usr/local/bin/node
COPY --from=web /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
  && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY LICENSE ./
COPY manage.py ./
COPY config ./config
COPY workbench ./workbench
COPY --from=web /src/workbench/web ./workbench/web
RUN useradd --create-home --home-dir /data --uid 1000 banco && mkdir -p /projects && chown banco /projects
USER banco
ENV HOME=/data BANCO_HOME=/data/banco SHELL=/bin/bash PYTHONUNBUFFERED=1
EXPOSE 8765
ENTRYPOINT ["tini", "--"]
CMD ["sh", "-c", "python manage.py migrate --verbosity 0 && python manage.py ensure_user && exec daphne -b 0.0.0.0 -p 8765 config.asgi:application"]
