# Jarvis AI chat for a free cloud host (Render). Build from the repo root:
#   docker build -f deploy/render/Dockerfile .
# Keys and settings come from the host's environment variables (see
# render.yaml); nothing secret is baked into the image.

# 1. Build the chat page
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm install --global "$(node -p 'require("./package.json").packageManager')" \
 && npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ .
RUN npm run build

# 2. The server
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONPATH=/app/src
WORKDIR /app
RUN pip install uv
COPY pyproject.toml uv.lock ./
# the project's pinned server dependencies, plus what the chat features use
RUN uv export --frozen --no-dev --extra server --extra inference-google --no-emit-project --no-hashes > /tmp/req.txt \
 && uv pip install --system -r /tmp/req.txt \
 && uv pip install --system "edge-tts>=7" "gTTS>=2.5" "av>=11,<20" "pillow>=10" "pypdfium2>=4" "pdfplumber>=0.10" "python-docx>=1.1" "ddgs>=9.11.4" \
        "psycopg[binary]>=3.2" "psycopg-pool>=3.2" \
 && rm /tmp/req.txt
COPY src/ src/
COPY --from=frontend /src/openjarvis/server/static src/openjarvis/server/static/
COPY deploy/render/start.sh /app/start.sh
# (a checkout on Windows may have changed the line endings)
RUN sed -i 's/\r$//' /app/start.sh && chmod +x /app/start.sh \
 && groupadd --system --gid 10001 jarvis \
 && useradd --system --uid 10001 --gid jarvis --create-home --home-dir /home/jarvis jarvis
ENV HOME=/home/jarvis
USER jarvis
EXPOSE 10000
CMD ["/app/start.sh"]
