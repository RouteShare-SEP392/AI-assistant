FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY assistant_api.py interpretation.py openai_provider.py ./

USER 10001:10001
EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8100/health/ready', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "assistant_api:app", "--host", "0.0.0.0", "--port", "8100", "--no-access-log"]
