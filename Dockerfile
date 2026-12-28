FROM node:24-bookworm-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/tsconfig.json ./
COPY frontend/src/ ./src/
RUN npm run build

FROM python:3.11-slim-bookworm AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CP_MODE=mock \
    CP_DATA=/data
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 creatorpilot \
    && useradd --uid 10001 --gid 10001 --no-create-home creatorpilot \
    && install -d -o creatorpilot -g creatorpilot /data
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM dependencies AS media
COPY requirements-media.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements-media.txt
COPY backend/ ./backend/
USER 10001:10001

FROM dependencies AS mock-base
COPY backend/ ./backend/
COPY --from=frontend /app/frontend/dist ./frontend/dist
USER 10001:10001

FROM mock-base AS youtube-api
USER root
RUN pip install --no-cache-dir cryptography==46.0.6
USER 10001:10001

FROM media AS youtube-worker
USER root
RUN pip install --no-cache-dir cryptography==46.0.6
USER 10001:10001

FROM mock-base AS mock
