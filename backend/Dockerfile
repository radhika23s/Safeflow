FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home safeflow && mkdir /data && chown safeflow:safeflow /data
COPY requirements.txt ./
RUN if [ "$(uname -m)" = "x86_64" ]; then sed -i 's/^xgboost>=2.1.1/xgboost-cpu>=3.1.0/' requirements.txt; fi \
    && python -m pip install --no-cache-dir -r requirements.txt
COPY *.py fraud_model.pkl model_metadata.json ./
COPY agents/ agents/
COPY configs/ configs/
COPY routers/ routers/
COPY models/import-xgb.json models/import-results.json models/
ENV DATABASE_URL=/data/horizon.db
USER safeflow
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
