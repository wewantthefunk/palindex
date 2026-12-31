FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY engine.py contains_index.py find.py index.py ./
COPY service/ service/

ENV PALINDEX_DATA_DIR=/data
ENV INDEX_FORWARD_PATH=/data/sorted_files.csv
ENV INDEX_REVERSE_PATH=/data/rev_sorted_files.csv
ENV INDEX_CONTAINS_PATH=/data/contains.idx
ENV SEARCH_WORKERS=4
ENV SEARCH_TIMEOUT=120
ENV HOST=0.0.0.0
ENV PORT=8080

EXPOSE 8080

# Use one Gunicorn worker so the in-memory cache, queues, and search workers are shared.
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "8", "--timeout", "120", "service.wsgi:app"]
