FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 EVALGATE_HOME=/app
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home app
COPY configs ./configs
COPY eval ./eval

USER app
EXPOSE 8000
# Picks the customer config and the model endpoint at run time, so one image serves every customer.
ENV EVALGATE_CUSTOMER=acme LLM_BASE_URL=http://ollama:11434/v1
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "evalgate.service:app", "--host", "0.0.0.0", "--port", "8000"]
