FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY domain.py ledger.py gateway.py server.py ./
CMD ["python", "server.py"]
