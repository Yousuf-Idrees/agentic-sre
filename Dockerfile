FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
# bake the embedding model into the image so retrieval works offline at runtime
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
COPY opspilot ./opspilot
COPY knowledge ./knowledge
COPY evals ./evals
COPY data/llm_cache ./data/llm_cache
RUN useradd -m -u 10001 opspilot && mkdir -p /app/data/runtime && chown -R opspilot /app/data /opt/fastembed
USER opspilot
EXPOSE 8000 8100
CMD ["uvicorn", "opspilot.app:app", "--host", "0.0.0.0", "--port", "8000"]
