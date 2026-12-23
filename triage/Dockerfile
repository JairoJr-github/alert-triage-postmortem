FROM python:3.12-slim
WORKDIR /app
COPY triage/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY triage/ ./
RUN mkdir -p /data && chown nobody /data
USER nobody
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8095"]
