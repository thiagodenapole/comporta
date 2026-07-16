# Comporta — imagem pro Coolify (Docker). Serviço stdlib, sem dependências.
FROM python:3.12-slim

WORKDIR /app
COPY comporta.py .

# comporta.db e api_keys.json moram no volume persistente /data (o laptop empurra a projeção pra lá)
ENV COMPORTA_HOST=0.0.0.0 \
    COMPORTA_PORT=8799 \
    COMPORTA_DB=/data/comporta.db \
    COMPORTA_KEYS=/data/api_keys.json \
    PYTHONIOENCODING=utf-8 \
    PYTHONUTF8=1

EXPOSE 8799
# health-check nativo (Coolify/Docker leem): serviço vivo = /health 200
HEALTHCHECK --interval=30s --timeout=4s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8799/health').status==200 else 1)"

CMD ["python", "comporta.py"]
