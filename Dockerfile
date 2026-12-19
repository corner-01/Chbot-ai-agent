FROM node:24-bookworm-slim AS frontend
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHBOT_MODE=demo \
    CHBOT_API_HOST=0.0.0.0
WORKDIR /srv/chbot
COPY requirements-web.txt ./
RUN python -m pip install --no-cache-dir -r requirements-web.txt \
    && groupadd --gid 10001 chbot \
    && useradd --uid 10001 --gid chbot --create-home chbot \
    && install -d -m 0750 -o chbot -g chbot /srv/chbot/data
COPY app/ ./app/
COPY memory/ ./memory/
COPY rag/ ./rag/
COPY skills/ ./skills/
COPY main.py LICENSE ./
COPY --from=frontend /build/web/dist ./web/dist
USER chbot
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3).close()"]
CMD ["python", "main.py"]
