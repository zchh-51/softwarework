FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 QINGHE_DB=/var/lib/qinghe/qinghe.db
WORKDIR /app
COPY requirements-phase2.txt ./
COPY qinghe-phase1/requirements.txt qinghe-phase1/requirements.txt
RUN pip install --no-cache-dir -r requirements-phase2.txt \
    && useradd --system --uid 10001 --no-create-home qinghe \
    && install -d -o qinghe -g qinghe /var/lib/qinghe
COPY qinghe-phase1/ qinghe-phase1/
COPY qinghe_phase2/ qinghe_phase2/
USER qinghe
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "qinghe_phase2.api:app", "--host", "0.0.0.0", "--port", "8000"]
