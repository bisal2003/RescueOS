# Stage 1: Build React/Vite Frontend
FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci --silent
COPY frontend/ ./
RUN npm run build

# Stage 2: FastAPI Backend + Static Bundle
FROM python:3.13-slim
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    ENABLE_EVAL_HOOKS=true \
    TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net \
    LLM_PROVIDER=gemini \
    LLM_MODEL=gemini-3.5-flash-lite

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY docs/ ./docs/
COPY pilot_pack/ ./pilot_pack/
COPY tests/ ./tests/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

EXPOSE 8000
CMD ["sh", "-c", "python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
