# Evrmore solo pool: a stratum server for EvrProgPoW GPU miners and its page. Python, aiohttp only.
FROM python:3.12-alpine

LABEL org.opencontainers.image.title="Evrmore Solo Pool"       org.opencontainers.image.source="https://github.com/cdonnachie/evrmore-solo-pool-docker"       org.opencontainers.image.licenses="MIT"

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt  && install -d -o 1000 -g 1000 /data
COPY evrpool ./evrpool

ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
USER 1000:1000
# Stratum, page
EXPOSE 54321 3000
CMD ["python", "-m", "evrpool"]
