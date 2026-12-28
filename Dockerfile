# The demo page as one small container. It needs no GPU: Patram itself runs elsewhere (serve_l4.sh).
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir "$(grep -oE '^pillow==[0-9.]+' requirements.txt)"
COPY . .
USER nobody
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8600
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "-c", "import os, urllib.request as r; r.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8600') + '/healthz', timeout=4)"]
CMD ["sh", "-c", "exec python demo.py --proxy --host ${HOST:-0.0.0.0} --port ${PORT:-8600}"]
