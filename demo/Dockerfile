FROM python:3.12-slim
RUN pip install --no-cache-dir prometheus-client==0.21.1
COPY demo/exporter.py /exporter.py
USER nobody
CMD ["python", "-u", "/exporter.py"]
