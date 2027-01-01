# The API on a server. It needs about 2 GB of memory, because it opens a real browser.
# Set there: API_TOKEN (a long secret), ALLOWED_HOSTS (the name of the server) and a disk for /data (price history)
FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && playwright install --with-deps chromium && mkdir /data
COPY . .
RUN python -m comparison.looks
ENV DEBUG=0 DATA_FOLDER=/data UPDATE_PRICES=1 PYTHONUNBUFFERED=1
# ONE worker: all searches are kept in the memory of one process
CMD gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 8
